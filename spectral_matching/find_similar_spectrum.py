#!/usr/bin/env python3
"""Map every MGF spectrum to the mzML spectra it belongs to (cosine > threshold).

With --gnps-params (or --gnps-filter) the GNPS peak filters of the job are
applied to both the queries and the references before scoring, and the job's
fragment tolerance and minimum matched peaks are used, so spectra are compared
the way GNPS compared them (see gnps_filters.py).

Scores are computed on the GPU with SimMS (doi:10.1093/bioinformatics/btaf081)
when it is installed and a CUDA device is present, otherwise with matchms on the
CPU; both give the same hits (see calculate_scores_gpu).
"""
import argparse
import functools
import json
import multiprocessing as mp
import os

import numpy as np
import pyteomics.mzml as pymzml
import pyteomics.mzxml as pymzxml
from matchms.importing import load_from_mgf
from matchms.similarity import CosineGreedy
from matchms.similarity.spectrum_similarity_functions import (
    collect_peak_pairs,
    score_best_matches,
)
from scipy.sparse import coo_matrix
from tqdm import tqdm

import gnps_filters


def _peaks_array(mz, intensities):
    """Peaks as the (n, 2) float64 array the matchms kernels expect, sorted by m/z."""
    mz = np.asarray(mz, dtype=np.float64)
    intensities = np.asarray(intensities, dtype=np.float64)
    if mz.size > 1 and np.any(mz[:-1] > mz[1:]):
        order = np.argsort(mz, kind="mergesort")
        mz, intensities = mz[order], intensities[order]
    return np.column_stack((mz, intensities))


def load_queries(path):
    queries = []
    for s in load_from_mgf(path):
        if s.mz.size == 0:
            continue
        if s.get("scans") is None:
            continue
        prec = s.get("precursor_mz")
        if not isinstance(prec, (int, float)) or prec <= 0:
            continue
        queries.append(
            {
                "peaks": _peaks_array(s.mz, s.intensities),
                "scans": str(s.get("scans")),
                "precursor_mz": float(prec),
            }
        )
    return queries


def _get_precursor_mz(spec):
    try:
        p = spec["precursorList"]["precursor"][0]
        mz = p.get("selectedIonList", {}).get("selectedIon", [{}])[0].get("selected ion m/z")
        if mz is None:
            mz = p.get("precursor m/z")
        return float(mz) if mz is not None else None
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _get_precursor_mz_mzxml(spec):
    try:
        p = spec["precursorMz"][0]
        mz = p["precursorMz"] if isinstance(p, dict) else p
        return float(mz) if mz is not None else None
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def read_spectrum_file(path):
    """Yield (peaks, precursor_mz, scan_id) for every usable MS2 spectrum.

    Handles both mzML and mzXML; MassIVE datasets contain a mix of the two.
    """
    if path.lower().endswith(".mzxml"):
        reader, level_key, scan_key = pymzxml.read, "msLevel", "num"
        get_precursor = _get_precursor_mz_mzxml
    else:
        reader, level_key, scan_key = pymzml.read, "ms level", "id"
        get_precursor = _get_precursor_mz
    with reader(path) as handle:
        for spec in handle:
            if spec.get(level_key) != 2:
                continue
            if "m/z array" not in spec or "intensity array" not in spec:
                continue
            if len(spec["m/z array"]) == 0:
                continue
            prec = get_precursor(spec)
            if prec is None or prec <= 0:
                continue
            yield (_peaks_array(spec["m/z array"], spec["intensity array"]),
                   prec, spec.get(scan_key) or spec.get("num"))


def _load_reference_file(task):
    mzml_dir, fn, settings = task
    out = []
    for peaks, prec, scan in read_spectrum_file(os.path.join(mzml_dir, fn)):
        if settings is not None:
            peaks = gnps_filters.preprocess(peaks, prec, **settings)
            if peaks.shape[0] == 0:
                continue
        out.append({"peaks": peaks, "precursor_mz": prec, "filename": fn,
                    "scan": scan})
    return out


def load_references(mzml_dir, num_workers=1, settings=None):
    """Every usable MS2 spectrum of the mzML/mzXML files in `mzml_dir`.

    `settings` (keyword arguments of gnps_filters.preprocess) filters the peaks.
    """
    files = sorted(f for f in os.listdir(mzml_dir)
                   if f.lower().endswith((".mzml", ".mzxml")))
    tasks = [(mzml_dir, fn, settings) for fn in files]
    references = []
    if num_workers > 1 and len(tasks) > 1:
        with mp.get_context("fork").Pool(min(num_workers, len(tasks))) as pool:
            for chunk in tqdm(pool.imap(_load_reference_file, tasks),
                              total=len(tasks), desc="Reading mzML"):
                references.extend(chunk)
    else:
        for task in tqdm(tasks, desc="Reading mzML"):
            references.extend(_load_reference_file(task))
    return references


# --------------------------------------------------------------------------- #
# Precursor m/z filter
# --------------------------------------------------------------------------- #

def precursor_window(precursor_mz, tol, unit="da"):
    """(low, high) precursor m/z bounds accepted around `precursor_mz`."""
    precursor_mz = np.asarray(precursor_mz, dtype=np.float64)
    delta = tol * 1e-6 * precursor_mz if unit == "ppm" else tol
    return precursor_mz - delta, precursor_mz + delta


def precursor_match(ref_precursors, query_precursors, tol, unit="da"):
    """Boolean mask: reference precursor lies inside the query's window."""
    low, high = precursor_window(query_precursors, tol, unit)
    ref_precursors = np.asarray(ref_precursors, dtype=np.float64)
    return (ref_precursors >= low) & (ref_precursors <= high)


def precursor_blocks(ref_precursors, query_precursors, tol, unit="da"):
    """[(ref_idx, query_idx)] arrays pairing each query with the references in its
    precursor window, found by binary search on the sorted precursors."""
    ref_prec = np.asarray(ref_precursors, dtype=np.float64)
    order = np.argsort(ref_prec, kind="mergesort")
    sorted_prec = ref_prec[order]
    low, high = precursor_window(query_precursors, tol, unit)
    lo = np.searchsorted(sorted_prec, low, side="left")
    hi = np.searchsorted(sorted_prec, high, side="right")
    return [(order[a:b], np.full(b - a, q, dtype=np.int64))
            for q, (a, b) in enumerate(zip(lo, hi)) if b > a]


# --------------------------------------------------------------------------- #
# Candidate pre-selection
#
# The cosine score of a pair is sum(u_i * v_j) over a *matching* between peaks
# that lie at most `tolerance` apart, where u and v are the peak weights
# normalised to unit length.  Binning the m/z axis with a bin width of
# `tolerance` and dilating the query bins by one on each side guarantees that
# every matchable pair (i, j) shares a column, so the binned dot product is an
# upper bound on the exact score (all weights are non-negative and each peak is
# used at most once).  Pairs whose bound stays below the threshold can therefore
# be dropped without ever running the expensive greedy matcher.
# --------------------------------------------------------------------------- #

def _weights(peaks, mz_power, intensity_power):
    w = peaks[:, 1] ** intensity_power
    if mz_power:
        w = w * peaks[:, 0] ** mz_power
    return w


def _binned_matrix(peak_list, tol, mz_power, intensity_power, bin_offset, n_bins,
                   dilate=False):
    """Row-normalised, m/z-binned weight matrix (one row per spectrum).

    Peaks falling outside the [bin_offset, bin_offset + n_bins) grid are dropped.
    They cannot match anything on the grid, so they contribute nothing to the
    score, while the normalisation still uses the *whole* spectrum.
    """
    rows, cols, data = [], [], []
    for i, peaks in enumerate(peak_list):
        w = _weights(peaks, mz_power, intensity_power)
        norm = np.sqrt(np.dot(w, w))
        if not norm > 0:
            continue
        b = np.floor(peaks[:, 0] / tol).astype(np.int64) - bin_offset
        u = w / norm
        if dilate:
            b = np.concatenate((b - 1, b, b + 1))
            u = np.tile(u, 3)
        inside = (b >= 0) & (b < n_bins)
        if not inside.all():
            b, u = b[inside], u[inside]
            if b.size == 0:
                continue
        rows.append(np.full(b.size, i, dtype=np.int64))
        cols.append(b)
        data.append(u)
    shape = (len(peak_list), n_bins)
    if not rows:
        return coo_matrix(shape).tocsr()
    matrix = coo_matrix(
        (np.concatenate(data), (np.concatenate(rows), np.concatenate(cols))),
        shape=shape,
    ).tocsr()
    matrix.sum_duplicates()
    return matrix


class QueryIndex:
    """Binned query spectra, reusable across many batches of reference spectra.

    Building the dilated query matrix is the expensive half of the pre-filter, so
    it is done once and then reused for every reference file that is streamed in.
    """

    def __init__(self, query_peaks, tol, mz_power=0.0, intensity_power=1.0,
                 threshold=0.9, max_block_nnz=10_000_000,
                 query_precursors=None, precursor_tol=None, precursor_unit="da"):
        mz_ranges = [p[:, 0] for p in query_peaks if p.size]
        if not mz_ranges:
            raise ValueError("no usable query spectra")
        self.tol = tol
        self.mz_power = mz_power
        self.intensity_power = intensity_power
        self.query_peaks = query_peaks
        self.n_queries = len(query_peaks)
        self.max_block_nnz = max_block_nnz
        # Optional precursor m/z filter; only applied when the reference
        # precursors are passed to candidates() as well.
        self.query_precursors = (None if query_precursors is None
                                 else np.asarray(query_precursors, dtype=np.float64))
        self.precursor_tol = precursor_tol
        self.precursor_unit = precursor_unit
        # Floating point slack, so the bound never rejects a pair sitting exactly
        # on the threshold.
        self.cutoff = threshold * (1.0 - 1e-9) - 1e-12
        self.bin_offset = int(np.floor(min(float(a[0]) for a in mz_ranges) / tol)) - 2
        self.n_bins = (int(np.floor(max(float(a[-1]) for a in mz_ranges) / tol))
                       - self.bin_offset + 3)
        self.matrix = _binned_matrix(query_peaks, tol, mz_power, intensity_power,
                                     self.bin_offset, self.n_bins,
                                     dilate=True).T.tocsc()

    def candidates(self, ref_peaks, ref_precursors=None):
        """Yield (ref_idx, query_idx) arrays for pairs that may reach the threshold.

        When the index was built with a precursor tolerance and `ref_precursors`
        is given, pairs whose precursor m/z differ by more than it are dropped.
        """
        use_precursor = (ref_precursors is not None and self.precursor_tol is not None
                         and self.query_precursors is not None)
        if use_precursor:
            ref_precursors = np.asarray(ref_precursors, dtype=np.float64)
        ref_matrix = _binned_matrix(ref_peaks, self.tol, self.mz_power,
                                    self.intensity_power, self.bin_offset,
                                    self.n_bins)
        block = max(1, int(self.max_block_nnz // max(len(ref_peaks), 1)))
        for start in range(0, self.n_queries, block):
            stop = min(start + block, self.n_queries)
            bound = (ref_matrix @ self.matrix[:, start:stop]).tocoo()
            keep = bound.data >= self.cutoff
            if use_precursor:
                keep &= precursor_match(ref_precursors[bound.row],
                                        self.query_precursors[bound.col + start],
                                        self.precursor_tol, self.precursor_unit)
            if not keep.any():
                continue
            yield bound.row[keep], bound.col[keep] + start


def select_candidates(ref_peaks, query_peaks, tol, mz_power, intensity_power,
                      threshold, max_block_nnz=10_000_000, ref_precursors=None,
                      query_precursors=None, precursor_tol=None, precursor_unit="da"):
    """Yield (ref_idx, query_idx) arrays for the pairs that may reach `threshold`."""
    if not any(p.size for p in query_peaks) or not any(p.size for p in ref_peaks):
        return
    index = QueryIndex(query_peaks, tol, mz_power, intensity_power, threshold,
                       max_block_nnz, query_precursors=query_precursors,
                       precursor_tol=precursor_tol, precursor_unit=precursor_unit)
    yield from index.candidates(ref_peaks, ref_precursors)


# --------------------------------------------------------------------------- #
# BLINK scoring
#
# BLINK (Harwood et al. 2023, doi:10.1038/s41598-023-40496-9,
# github.com/biorack/blink) scores every pair at once with the binned product
# above, used as the score itself rather than as a bound.  Reproduced from
# blink.discretize_spectra / score_sparse_spectra (network_score=False):
#   * zero-intensity peaks are dropped, intensities raised to intensity_power
#     and each spectrum normalised to unit length;
#   * m/z is binned with rint(mz / bin_width);
#   * every query peak is spread over the offsets
#     arange(-n // 2 + 1, n // 2 + 1), n = int(2 * tolerance / bin_width - 1);
#   * score ("mzi") = sum of u_i * v_j over the peak pairs sharing a bin, and
#     matches ("mzc") = the number of those pairs.
# Peaks are not matched one to one, so a peak can count against several peaks
# of the other spectrum and the score can exceed 1, as in BLINK.
# --------------------------------------------------------------------------- #

BLINK_BIN_WIDTH = 0.001
BLINK_INTENSITY_POWER = 0.5


def _blink_offsets(tol, bin_width):
    n = int(2 * (tol / bin_width) - 1)
    return np.arange(-n // 2 + 1, n // 2 + 1)


def _blink_matrices(peak_list, bin_width, intensity_power, bin_offset, n_bins,
                    offsets=None):
    """(weight, count) CSR matrices, one row per spectrum, columns = m/z bins.

    Peaks binned outside [bin_offset, bin_offset + n_bins) are dropped: no
    peak of the other side can share their bin.
    """
    rows, cols, data = [], [], []
    for i, peaks in enumerate(peak_list):
        peaks = peaks[peaks[:, 1] > 0]
        if not peaks.shape[0]:
            continue
        w = peaks[:, 1] ** intensity_power
        u = w / np.linalg.norm(w)
        b = np.rint(peaks[:, 0] / bin_width).astype(np.int64) - bin_offset
        if offsets is not None:
            b = np.add.outer(b, offsets).ravel()
            u = np.repeat(u, offsets.size)
        inside = (b >= 0) & (b < n_bins)
        if not inside.all():
            b, u = b[inside], u[inside]
            if b.size == 0:
                continue
        rows.append(np.full(b.size, i, dtype=np.int64))
        cols.append(b)
        data.append(u)
    shape = (len(peak_list), n_bins)
    if not rows:
        empty = coo_matrix(shape).tocsr()
        return empty, empty.copy()
    rows, cols = np.concatenate(rows), np.concatenate(cols)
    # Not summed per bin: a duplicate entry is one more peak pair in the counts.
    weights = coo_matrix((np.concatenate(data), (rows, cols)), shape=shape).tocsr()
    counts = coo_matrix((np.ones(rows.size), (rows, cols)), shape=shape).tocsr()
    return weights, counts


class BlinkIndex:
    """Binned query spectra scored against batches of references the BLINK way.

    Same interface idea as QueryIndex, but score() returns final scores:
    [(ref_idx, query_idx, score, matches)] with score >= threshold.
    """

    def __init__(self, query_peaks, tol=0.01, bin_width=BLINK_BIN_WIDTH,
                 intensity_power=BLINK_INTENSITY_POWER, threshold=0.9,
                 max_block_nnz=10_000_000, query_precursors=None,
                 precursor_tol=None, precursor_unit="da"):
        mz_ranges = [p[:, 0] for p in query_peaks if p.size]
        if not mz_ranges:
            raise ValueError("no usable query spectra")
        self.bin_width = bin_width
        self.intensity_power = intensity_power
        self.threshold = threshold
        self.n_queries = len(query_peaks)
        self.max_block_nnz = max_block_nnz
        self.query_precursors = (None if query_precursors is None
                                 else np.asarray(query_precursors, dtype=np.float64))
        self.precursor_tol = precursor_tol
        self.precursor_unit = precursor_unit
        offsets = _blink_offsets(tol, bin_width)
        lo = int(np.rint(min(float(a.min()) for a in mz_ranges) / bin_width))
        hi = int(np.rint(max(float(a.max()) for a in mz_ranges) / bin_width))
        self.bin_offset = lo + int(offsets.min()) - 1
        self.n_bins = hi + int(offsets.max()) + 2 - self.bin_offset
        weights, counts = _blink_matrices(query_peaks, bin_width, intensity_power,
                                          self.bin_offset, self.n_bins, offsets)
        self.weights, self.counts = weights.T.tocsc(), counts.T.tocsc()

    def score(self, ref_peaks, ref_precursors=None, min_matched=1):
        use_precursor = (ref_precursors is not None and self.precursor_tol is not None
                         and self.query_precursors is not None)
        if use_precursor:
            ref_precursors = np.asarray(ref_precursors, dtype=np.float64)
        ref_w, ref_c = _blink_matrices(ref_peaks, self.bin_width,
                                       self.intensity_power, self.bin_offset,
                                       self.n_bins)
        out = []
        block = max(1, int(self.max_block_nnz // max(len(ref_peaks), 1)))
        for start in range(0, self.n_queries, block):
            stop = min(start + block, self.n_queries)
            score = (ref_w @ self.weights[:, start:stop]).tocsr()
            matches = (ref_c @ self.counts[:, start:stop]).tocsr()
            score.sort_indices()
            matches.sort_indices()
            # Same sparsity pattern: every weight is positive.
            score, matches = score.tocoo(), matches.tocoo()
            keep = (score.data >= self.threshold) & (matches.data >= min_matched)
            if use_precursor:
                keep &= precursor_match(ref_precursors[score.row],
                                        self.query_precursors[score.col + start],
                                        self.precursor_tol, self.precursor_unit)
            for r, q, v, n in zip(score.row[keep].tolist(),
                                  (score.col[keep] + start).tolist(),
                                  score.data[keep].tolist(),
                                  matches.data[keep].tolist()):
                out.append((r, q, float(v), int(round(n))))
        return out


# --------------------------------------------------------------------------- #
# Entropy similarity (ms-entropy)
#
# Flash entropy search (Li & Fiehn 2023, doi:10.1038/s41592-023-02012-9,
# pypi.org/project/ms-entropy) indexes a set of spectra by fragment m/z, so one
# spectrum is scored against all of them in time proportional to the peaks it
# shares with them.  Here the queries are indexed once and every reference scan
# is searched against them (identity search: precursor within the tolerance).
# Both sides go through ms-entropy's own cleaning, which the search requires:
# peaks above precursor - 1.6 Da and below 1% of the base peak are dropped,
# peaks closer than 0.05 Da are merged and intensities sum to 1.  The score is
# the weighted spectral entropy similarity (0 to 1), not a cosine.
# --------------------------------------------------------------------------- #

class EntropyIndex:
    """Query spectra indexed by FlashEntropySearch; score() returns
    [(ref_idx, query_idx, entropy similarity, matched peaks)] >= threshold."""

    def __init__(self, query_peaks, tol, threshold=0.9, query_precursors=None,
                 precursor_tol=None, precursor_unit="da"):
        from ms_entropy import FlashEntropySearch
        if query_precursors is None:
            raise ValueError("entropy search needs the query precursor m/z")
        self.tol = tol
        self.threshold = threshold
        self.query_precursors = np.asarray(query_precursors, dtype=np.float64)
        self.precursor_tol = precursor_tol
        self.precursor_unit = precursor_unit
        self.search = FlashEntropySearch(max_ms2_tolerance_in_da=max(tol, 0.024))
        library = [{"precursor_mz": float(prec), "query": i,
                    "peaks": np.asarray(peaks, dtype=np.float32)}
                   for i, (peaks, prec) in enumerate(zip(query_peaks,
                                                         query_precursors))]
        max_mz = max((float(p[:, 0].max()) for p in query_peaks if p.size),
                     default=0.0)
        # build_index sorts the spectra by precursor and drops the ones its
        # cleaning empties; "query" maps its order back to ours.  The default
        # max_indexed_mz (1500) would silently ignore heavier fragments.
        kept = self.search.build_index(library, max_indexed_mz=max_mz + 1.0)
        self.query_ids = np.array([s["query"] for s in kept], dtype=np.int64)

    def score(self, ref_peaks, ref_precursors, min_matched=1):
        out = []
        if not self.query_ids.size:
            return out
        use_precursor = self.precursor_tol is not None
        for r, (peaks, prec) in enumerate(zip(ref_peaks, ref_precursors)):
            peaks = self.search.clean_spectrum_for_search(
                prec, np.asarray(peaks, dtype=np.float32))
            if not len(peaks):
                continue
            # ms-entropy keeps precursors in float32, which can push a pair
            # sitting on the edge out of its window: search a slightly wider
            # one, then precursor_match() below applies the exact window
            # (each query's own one for ppm).
            if not use_precursor:
                ms1_tol = np.inf
            elif self.precursor_unit == "ppm":
                ms1_tol = self.precursor_tol * 1e-6 * (prec + 1.0) * 1.01 + 1e-3
            else:
                ms1_tol = self.precursor_tol + 1e-3
            similarity, matched = self.search.identity_search(
                prec, peaks, ms1_tolerance_in_da=ms1_tol,
                ms2_tolerance_in_da=self.tol, output_matched_peak_number=True)
            hits = np.flatnonzero((similarity >= self.threshold)
                                  & (matched >= min_matched))
            if not hits.size:
                continue
            queries = self.query_ids[hits]
            if use_precursor:
                ok = precursor_match(prec, self.query_precursors[queries],
                                     self.precursor_tol, self.precursor_unit)
                hits, queries = hits[ok], queries[ok]
            for h, q in zip(hits.tolist(), queries.tolist()):
                out.append((r, q, float(similarity[h]), int(matched[h])))
        return out


# --------------------------------------------------------------------------- #
# Exact scoring
# --------------------------------------------------------------------------- #

# Set in the parent before the pool is forked, so workers inherit the peak
# arrays copy-on-write instead of having them pickled through a pipe.
_STATE = None


def _score_pairs(pairs):
    ref_peaks, query_peaks, tol, mz_power, intensity_power, threshold = _STATE
    out = []
    for ref_idx, query_idx in pairs:
        spec1 = ref_peaks[ref_idx]
        spec2 = query_peaks[query_idx]
        matching_pairs = collect_peak_pairs(
            spec1, spec2, tol, shift=0.0,
            mz_power=mz_power, intensity_power=intensity_power,
        )
        if matching_pairs is None:
            continue
        matching_pairs = matching_pairs[
            np.argsort(matching_pairs[:, 2], kind="mergesort")[::-1], :
        ]
        value, n_matched = score_best_matches(
            matching_pairs, spec1, spec2, mz_power, intensity_power
        )
        if value < threshold:
            continue
        out.append((ref_idx, query_idx, float(value), int(n_matched)))
    return len(pairs), out


def _warm_up_jit(tol, mz_power, intensity_power):
    """Compile the numba kernels once in the parent so the forks inherit the code."""
    dummy = np.array([[100.0, 1.0], [200.0, 1.0]])
    pairs = collect_peak_pairs(dummy, dummy, tol, shift=0.0,
                               mz_power=mz_power, intensity_power=intensity_power)
    score_best_matches(pairs, dummy, dummy, mz_power, intensity_power)


def calculate_scores_parallel(ref_peaks, query_peaks, cosine,
                              num_workers=None, score_threshold=0.0,
                              batch_size=4096, ref_precursors=None,
                              query_precursors=None, precursor_tol=None,
                              precursor_unit="da"):
    """Score reference/query pairs; return (ref_idx, query_idx, score, n_matched).

    With `precursor_tol` set (and both precursor lists given) only pairs whose
    precursor m/z agree within that tolerance (Da, or ppm of the query precursor
    when `precursor_unit="ppm"`) are scored.
    """
    global _STATE
    tol, mz_power = cosine.tolerance, cosine.mz_power
    intensity_power = cosine.intensity_power
    num_workers = num_workers or os.cpu_count() or 1

    use_precursor = (precursor_tol is not None and ref_precursors is not None
                     and query_precursors is not None)
    if score_threshold > 0:
        blocks = list(select_candidates(
            ref_peaks, query_peaks, tol, mz_power, intensity_power, score_threshold,
            ref_precursors=ref_precursors if use_precursor else None,
            query_precursors=query_precursors if use_precursor else None,
            precursor_tol=precursor_tol if use_precursor else None,
            precursor_unit=precursor_unit,
        ))
    elif use_precursor:
        # No score pre-filter: pair each query with the references inside its
        # precursor window.
        blocks = precursor_blocks(ref_precursors, query_precursors, precursor_tol,
                                  precursor_unit)
    else:
        blocks = None
    if blocks is not None:
        n_candidates = sum(len(rows) for rows, _ in blocks)
    else:
        n_candidates = len(ref_peaks) * len(query_peaks)
    if n_candidates == 0:
        return []

    def batches():
        if blocks is None:
            for query_idx in range(len(query_peaks)):
                for start in range(0, len(ref_peaks), batch_size):
                    stop = min(start + batch_size, len(ref_peaks))
                    yield [(r, query_idx) for r in range(start, stop)]
        else:
            for rows, cols in blocks:
                for start in range(0, len(rows), batch_size):
                    stop = min(start + batch_size, len(rows))
                    yield list(zip(rows[start:stop].tolist(),
                                   cols[start:stop].tolist()))

    _warm_up_jit(tol, mz_power, intensity_power)
    _STATE = (ref_peaks, query_peaks, tol, mz_power, intensity_power, score_threshold)
    num_workers = max(1, min(num_workers, -(-n_candidates // batch_size)))

    results = []
    try:
        with mp.get_context("fork").Pool(num_workers) as pool:
            with tqdm(total=n_candidates, desc="Calculating similarities",
                      unit="pair") as bar:
                for n_done, matches in pool.imap_unordered(_score_pairs, batches(),
                                                           chunksize=4):
                    results.extend(matches)
                    bar.update(n_done)
    finally:
        _STATE = None
    return results


# --------------------------------------------------------------------------- #
# GPU scoring with SimMS
#
# SimMS (Onoprishvili et al. 2025, doi:10.1093/bioinformatics/btaf081,
# github.com/PangeAI/simms) runs the matchms greedy cosine as a CUDA kernel,
# one thread per reference/query pair over padded batches of spectra.  It
# matches matchms within +/-0.001 for 99.99% of pairs.  The exceptions are
# float32 rounding of peaks lying exactly at the tolerance, and pairs with
# more candidate peak pairs than `match_limit` (flagged "overflow").  SimMS
# also silently truncates spectra to `n_max_peaks`.  To keep the output equal
# to the CPU path, three kinds of pair are rescored with matchms on the CPU:
# overflowed pairs, pairs scoring within GPU_RESCORE_MARGIN of the threshold,
# and every pair that involves a spectrum longer than `n_max_peaks`.
#
# With a precursor tolerance, queries are sorted by precursor m/z and sent in
# chunks.  Each chunk goes with the references whose precursor can fall into
# one of its windows, so the kernel never scores the full R x Q grid.
# --------------------------------------------------------------------------- #

GPU_RESCORE_MARGIN = 1e-3


def _matchms_spectrum(peaks):
    from matchms import Spectrum
    return Spectrum(mz=peaks[:, 0], intensities=peaks[:, 1],
                    metadata_harmonization=False)


def _precursor_chunks(ref_prec, query_prec, chunk, tol, unit):
    """Yield (ref_idx, query_idx) arrays: queries in precursor order, `chunk` at a
    time, with every reference whose precursor lies in one of their windows."""
    q_order = np.argsort(query_prec, kind="mergesort")
    r_order = np.argsort(ref_prec, kind="mergesort")
    r_sorted = ref_prec[r_order]
    low, high = precursor_window(query_prec[q_order], tol, unit)
    for start in range(0, len(q_order), chunk):
        stop = min(start + chunk, len(q_order))
        a = np.searchsorted(r_sorted, low[start:stop].min(), side="left")
        b = np.searchsorted(r_sorted, high[start:stop].max(), side="right")
        if b > a:
            yield r_order[a:b], q_order[start:stop]


@functools.lru_cache(maxsize=None)
def _cuda_kernel(tol, mz_power, intensity_power, batch_size, n_max_peaks,
                 match_limit, sparse_threshold):
    """SimMS compiles its CUDA kernel in the constructor: build each one once."""
    from simms.similarity import CudaCosineGreedy
    return CudaCosineGreedy(tolerance=tol, mz_power=mz_power,
                            intensity_power=intensity_power,
                            batch_size=batch_size, n_max_peaks=n_max_peaks,
                            match_limit=match_limit,
                            sparse_threshold=sparse_threshold)


class GpuScorer:
    """Query spectra prepared once for SimMS, scored against batch after batch of
    references (see calculate_scores_gpu for the scoring rules)."""

    def __init__(self, query_peaks, tol, mz_power=0.0, intensity_power=1.0,
                 score_threshold=0.0, query_precursors=None, precursor_tol=None,
                 precursor_unit="da", batch_size=2048, n_max_peaks=1024,
                 match_limit=2048, progress=True):
        self.query_peaks = query_peaks
        self.tol, self.mz_power = tol, mz_power
        self.intensity_power = intensity_power
        self.score_threshold = score_threshold
        self.query_prec = (None if query_precursors is None
                           else np.asarray(query_precursors, dtype=np.float64))
        self.precursor_tol, self.precursor_unit = precursor_tol, precursor_unit
        self.batch_size, self.n_max_peaks = batch_size, n_max_peaks
        self.progress = progress
        self.kernel = _cuda_kernel(tol, mz_power, intensity_power, batch_size,
                                   n_max_peaks, match_limit,
                                   max(0.0, score_threshold - GPU_RESCORE_MARGIN))
        self.query_long = np.array([p.shape[0] > n_max_peaks for p in query_peaks],
                                   dtype=bool)
        self.query_short = np.flatnonzero(~self.query_long)
        self.query_spectra = [_matchms_spectrum(query_peaks[j])
                              for j in self.query_short]

    def score(self, ref_peaks, ref_precursors=None):
        """[(ref_idx, query_idx, score, n_matched)] for pairs reaching the threshold."""
        global _STATE
        if not ref_peaks:
            return []
        n_max_peaks, score_threshold = self.n_max_peaks, self.score_threshold
        query_prec, query_short = self.query_prec, self.query_short
        precursor_tol, precursor_unit = self.precursor_tol, self.precursor_unit
        use_precursor = (precursor_tol is not None and ref_precursors is not None
                         and query_prec is not None)
        ref_prec = (np.asarray(ref_precursors, dtype=np.float64) if use_precursor
                    else None)

        ref_long = np.array([p.shape[0] > n_max_peaks for p in ref_peaks], dtype=bool)
        ref_short = np.flatnonzero(~ref_long)
        ref_spectra = [_matchms_spectrum(ref_peaks[i]) for i in ref_short]

        if not (ref_short.size and query_short.size):
            chunks = []
        elif use_precursor:
            # Positions inside ref_short / query_short.
            chunks = list(_precursor_chunks(ref_prec[ref_short], query_prec[query_short],
                                            self.batch_size, precursor_tol,
                                            precursor_unit))
        else:
            chunks = [(np.arange(ref_short.size), np.arange(query_short.size))]

        results, rescore = [], []
        for r_pos, q_pos in tqdm(chunks, desc="Calculating similarities (GPU)",
                                 unit="chunk", disable=not self.progress):
            sp = self.kernel.matrix([ref_spectra[i] for i in r_pos],
                                    [self.query_spectra[j] for j in q_pos],
                                    array_type="sparse")
            if not len(sp.row):
                continue
            rows = ref_short[r_pos[sp.row]]
            cols = query_short[q_pos[sp.col]]
            score = sp.data["sparse_score"]
            matched = sp.data["sparse_matches"]
            overflow = sp.data["sparse_overflow"]
            keep = np.ones(rows.size, dtype=bool)
            if use_precursor:
                keep = precursor_match(ref_prec[rows], query_prec[cols], precursor_tol,
                                       precursor_unit)
            # The CPU path never reports pairs without a single matched peak.
            exact = keep & ~overflow & (matched > 0)
            if score_threshold > 0:
                exact &= score >= score_threshold + GPU_RESCORE_MARGIN
            for r, q, v, n in zip(rows[exact].tolist(), cols[exact].tolist(),
                                  score[exact].tolist(), matched[exact].tolist()):
                results.append((r, q, float(v), int(n)))
            borderline = keep & overflow
            if score_threshold > 0:
                borderline |= keep & (score < score_threshold + GPU_RESCORE_MARGIN)
            rescore.extend(zip(rows[borderline].tolist(), cols[borderline].tolist()))

        # Pairs SimMS would truncate: every candidate holding a long spectrum.
        long_pairs = []
        if ref_long.any() or self.query_long.any():
            all_refs = np.arange(len(ref_peaks))
            sides = [(all_refs, np.flatnonzero(self.query_long)),   # long queries
                     (np.flatnonzero(ref_long), query_short)]       # long refs
            for r_idx, q_idx in sides:
                if not (r_idx.size and q_idx.size):
                    continue
                if use_precursor:
                    for rows, cols in precursor_blocks(ref_prec[r_idx],
                                                       query_prec[q_idx],
                                                       precursor_tol, precursor_unit):
                        long_pairs.extend(zip(r_idx[rows].tolist(),
                                              q_idx[cols].tolist()))
                else:
                    long_pairs.extend((int(r), int(q)) for q in q_idx for r in r_idx)

        cpu_pairs = rescore + long_pairs
        if cpu_pairs:
            if self.progress:
                print(f"Rescoring {len(rescore)} borderline/overflow pairs and "
                      f"{len(long_pairs)} pairs with spectra over {n_max_peaks} "
                      f"peaks on the CPU")
            _warm_up_jit(self.tol, self.mz_power, self.intensity_power)
            _STATE = (ref_peaks, self.query_peaks, self.tol, self.mz_power,
                      self.intensity_power, score_threshold)
            try:
                results.extend(_score_pairs(cpu_pairs)[1])
            finally:
                _STATE = None
        return results


def calculate_scores_gpu(ref_peaks, query_peaks, cosine, score_threshold=0.0,
                         ref_precursors=None, query_precursors=None,
                         precursor_tol=None, precursor_unit="da", batch_size=2048,
                         n_max_peaks=1024, match_limit=2048):
    """GPU (SimMS) version of calculate_scores_parallel(), same arguments and output."""
    if not query_peaks:
        return []
    use_precursor = (precursor_tol is not None and ref_precursors is not None
                     and query_precursors is not None)
    scorer = GpuScorer(query_peaks, cosine.tolerance, cosine.mz_power,
                       cosine.intensity_power, score_threshold,
                       query_precursors=query_precursors if use_precursor else None,
                       precursor_tol=precursor_tol if use_precursor else None,
                       precursor_unit=precursor_unit, batch_size=batch_size,
                       n_max_peaks=n_max_peaks, match_limit=match_limit)
    return scorer.score(ref_peaks, ref_precursors if use_precursor else None)


def gpu_available():
    try:
        import simms  # noqa: F401
        from numba import cuda
        return cuda.is_available()
    except ImportError:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mgf", help="MGF file (each spectrum is a query)")
    ap.add_argument("mzml_dir", help="Directory of mzML files")
    ap.add_argument("--tol", type=float, default=None,
                    help="Fragment m/z tolerance (Da). Default: the job's "
                         "fragment tolerance with --gnps-params, else 0.01.")
    ap.add_argument("--score-threshold", type=float, default=0.9)
    ap.add_argument("--min-matched-peaks", type=int, default=None,
                    help="Discard hits with fewer matched peaks. Default: the "
                         "job's minimum matched peaks with --gnps-params, else 1.")
    ap.add_argument("--precursor-tol", type=float, default=0.02,
                    help="Max precursor m/z difference between query and reference "
                         "(unit set by --precursor-unit). Default: 0.02 Da.")
    ap.add_argument("--precursor-unit", choices=("da", "ppm"), default="da")
    ap.add_argument("--no-precursor-filter", action="store_true",
                    help="Match on fragments only, ignoring precursor m/z.")
    ap.add_argument("--gnps-params",
                    help="params.xml (GNPS1) or job_parameters.yaml (GNPS2) of the "
                         "GNPS job: apply its peak filters (workflow flavour, "
                         "WINDOW_FILTER, FILTER_PRECURSOR_WINDOW) to queries and "
                         "references, and take its fragment tolerance and minimum "
                         "matched peaks (classical MN and FBMN alike).")
    ap.add_argument("--gnps-filter", choices=("none", gnps_filters.FBMN,
                                              gnps_filters.CLASSIC),
                    help="Force a filter flavour (all filters on unless "
                         "--gnps-params switches them off). Default: from "
                         "--gnps-params, else none.")
    ap.add_argument("--workers", type=int, default=os.cpu_count(),
                    help="Number of parallel workers")
    ap.add_argument("--backend", choices=("auto", "cpu", "gpu"), default="auto",
                    help="gpu: SimMS CUDA kernel; cpu: matchms in a process pool; "
                         "auto: gpu when SimMS and a CUDA device are available.")
    ap.add_argument("--batch-size", type=int, default=2048,
                    help="SimMS batch size (spectra per side of a GPU block).")
    ap.add_argument("--n-max-peaks", type=int, default=1024,
                    help="SimMS peak limit; pairs with longer spectra are scored "
                         "on the CPU.")
    ap.add_argument("--match-limit", type=int, default=2048,
                    help="SimMS candidate peak pairs per spectrum pair; pairs "
                         "that overflow it are rescored on the CPU.")
    ap.add_argument("--output", default='output.csv', help="Write JSON to this file")
    args = ap.parse_args()

    params = {}
    if args.gnps_params:
        params = (gnps_filters.read_gnps2_params(args.gnps_params)
                  if args.gnps_params.lower().endswith((".yaml", ".yml"))
                  else gnps_filters.read_gnps_params(args.gnps_params))
    settings = None
    if args.gnps_filter != "none" and (args.gnps_params or args.gnps_filter):
        settings = gnps_filters.filter_settings(params, kind=args.gnps_filter)
    print("Peak filtering:", settings)
    matching = gnps_filters.matching_settings(params)
    tol = args.tol if args.tol is not None else matching["tolerance"] or 0.01
    min_matched = (args.min_matched_peaks if args.min_matched_peaks is not None
                   else matching["min_matched_peaks"] or 1)
    backend = args.backend
    if backend == "auto":
        backend = "gpu" if gpu_available() else "cpu"
    print(f"Matching: tolerance={tol} Da, min matched peaks={min_matched}, "
          f"score threshold={args.score_threshold}, backend={backend}")

    queries = load_queries(args.mgf)
    if settings is not None:
        for q in queries:
            q["peaks"] = gnps_filters.preprocess(q["peaks"], q["precursor_mz"],
                                                 **settings)
        queries = [q for q in queries if q["peaks"].shape[0]]
    references = load_references(args.mzml_dir, num_workers=args.workers,
                                 settings=settings)

    common = {
        "score_threshold": args.score_threshold,
        "ref_precursors": [r["precursor_mz"] for r in references],
        "query_precursors": [q["precursor_mz"] for q in queries],
        "precursor_tol": None if args.no_precursor_filter else args.precursor_tol,
        "precursor_unit": args.precursor_unit,
    }
    ref_peaks = [r["peaks"] for r in references]
    query_peaks = [q["peaks"] for q in queries]
    if backend == "gpu":
        scores = calculate_scores_gpu(
            ref_peaks, query_peaks, CosineGreedy(tolerance=tol),
            batch_size=args.batch_size, n_max_peaks=args.n_max_peaks,
            match_limit=args.match_limit, **common)
    else:
        scores = calculate_scores_parallel(
            ref_peaks, query_peaks, CosineGreedy(tolerance=tol),
            num_workers=args.workers, **common)

    results = {}
    for ref_idx, query_idx, value, n_matched in scores:
        if n_matched < min_matched:
            continue
        reference = references[ref_idx]
        results.setdefault(queries[query_idx]["scans"], []).append(
            {
                "file": reference["filename"],
                "scan": reference["scan"],
                "precursor_mz": reference["precursor_mz"],
                "score": round(value, 4),
                "matched": n_matched,
            }
        )

    for key in results:
        results[key].sort(key=lambda x: (-x["score"], str(x["file"]), str(x["scan"])))

    with open(args.output, "w") as fh:
        json.dump(results, fh, indent=2)


if __name__ == "__main__":
    main()
