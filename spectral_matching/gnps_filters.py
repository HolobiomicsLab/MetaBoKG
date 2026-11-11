"""GNPS MS/MS peak filters, reproduced so reference spectra can be treated like
the spectra GNPS networked.

Two implementations exist in GNPS and they disagree:

* Classical molecular networking (METABOLOMICS-SNETS, -V2) filters inside the
  main_specnets binary (ExecMergeConvert.cpp).  WINDOW_FILTER keeps a peak if
  it is among the 6 most intense within +/-50 Da of it; FILTER_PRECURSOR_WINDOW
  then removes peaks strictly between precursor - 17 and precursor + 15 (the
  constants compiled into the binary; the documentation says +/-17).  The MGF
  the job exports is already filtered, and its m/z values carry 6 decimals.

* Feature-based molecular networking uses filter_spectra.py (GNPS_Workflows,
  unchanged since 2020-06-17).  It keeps the 6 most intense peaks of each fixed
  50 Da bucket (int(mz / 50)), then removes peaks within +/-20 Da of the
  precursor.  Both steps are switched on by FILTER_PRECURSOR_WINDOW alone;
  WINDOW_FILTER is never read.  The exported spectra/specs_ms.mgf is the
  *unfiltered* copy, so queries have to be filtered as well.  GNPS2 runs the
  same script (Feature_Based_Molecular_Networking_Workflow, GNPS_sharedcode)
  with job_parameters.yaml passed as-is, so a precursor_filter of 'yes' or
  'no' is not "1" and nothing is filtered.

Both workflows then pair spectra with the same matching parameters: a fragment
tolerance, a minimum number of matched peaks and a minimum cosine
(matching_settings()), so a search can compare spectra the way the job did.
"""
import xml.etree.ElementTree as ET

import numpy as np
import yaml

CLASSIC = "classic"
FBMN = "fbmn"

WINDOW_SIZE, WINDOW_TOP_PEAKS = 50.0, 6
CLASSIC_PRECURSOR_BELOW, CLASSIC_PRECURSOR_ABOVE = 17.0, 15.0
FBMN_PRECURSOR_TOLERANCE = 20.0
MZ_DECIMALS = 6


# --------------------------------------------------------------------------- #
# Classical molecular networking (main_specnets)
# --------------------------------------------------------------------------- #

def sliding_window_filter(peaks, window=WINDOW_SIZE, top=WINDOW_TOP_PEAKS):
    """Keep a peak if fewer than `top` peaks within +/-`window` Da are more intense."""
    mz, intensities = peaks[:, 0], peaks[:, 1]
    lo = np.searchsorted(mz, mz - window, side="right")
    hi = np.searchsorted(mz, mz + window, side="left")
    keep = np.fromiter(
        ((intensities[a:b] > x).sum() < top for a, b, x in zip(lo, hi, intensities)),
        dtype=bool, count=len(mz),
    )
    return peaks[keep]


def classic_precursor_filter(peaks, precursor_mz, below=CLASSIC_PRECURSOR_BELOW,
                             above=CLASSIC_PRECURSOR_ABOVE):
    """Drop peaks strictly between precursor - `below` and precursor + `above`."""
    mz = peaks[:, 0]
    return peaks[(mz <= precursor_mz - below) | (mz >= precursor_mz + above)]


# --------------------------------------------------------------------------- #
# Feature-based molecular networking (filter_spectra.py)
# --------------------------------------------------------------------------- #

def bucket_window_filter(peaks, window=WINDOW_SIZE, top=WINDOW_TOP_PEAKS):
    """Keep the `top` most intense peaks of every int(mz / window) bucket.

    Ties keep the earlier peak, like the stable sort GNPS uses.
    """
    if peaks.shape[0] == 0:
        return peaks
    bucket = (peaks[:, 0] / window).astype(np.int64)
    order = np.lexsort((np.arange(len(peaks)), -peaks[:, 1], bucket))
    sorted_bucket = bucket[order]
    starts = np.flatnonzero(np.r_[True, sorted_bucket[1:] != sorted_bucket[:-1]])
    rank = np.arange(len(order)) - np.repeat(starts, np.diff(np.r_[starts, len(order)]))
    keep = np.zeros(len(peaks), dtype=bool)
    keep[order[rank < top]] = True
    return peaks[keep]


def fbmn_precursor_filter(peaks, precursor_mz, tolerance=FBMN_PRECURSOR_TOLERANCE):
    """Keep peaks more than `tolerance` Da away from the precursor."""
    return peaks[np.abs(peaks[:, 0] - precursor_mz) > tolerance]


# --------------------------------------------------------------------------- #
# Settings and dispatch
# --------------------------------------------------------------------------- #

def read_gnps_params(params_xml):
    """{parameter name: value} of a GNPS job's params.xml."""
    return {el.get("name"): (el.text or "").strip()
            for el in ET.parse(params_xml).getroot().iter("parameter")}


def read_gnps2_params(job_parameters_yaml):
    """GNPS2 job_parameters.yaml, under the GNPS1 parameter names.

    Values are kept as the strings Nextflow hands to the workflow scripts.
    """
    with open(job_parameters_yaml) as fh:
        raw = yaml.safe_load(fh) or {}
    def text(value):
        if isinstance(value, bool):  # an unquoted yes/no reaches Nextflow as true/false
            return "true" if value else "false"
        return "" if value is None else str(value)
    return {"workflow": text(raw.get("workflowname")),
            "FILTER_PRECURSOR_WINDOW": text(raw.get("precursor_filter", "1")),
            "WINDOW_FILTER": text(raw.get("window_filter", "1")),
            "tolerance.Ion_tolerance": text(raw.get("fragment_tolerance")),
            "tolerance.PM_tolerance": text(raw.get("pm_tolerance")),
            "MIN_MATCHED_PEAKS": text(raw.get("networking_min_matched_peaks")),
            "PAIRS_MIN_COSINE": text(raw.get("networking_min_cosine"))}


def workflow_kind(params):
    """FBMN, CLASSIC or None, from the `workflow` parameter (GNPS1 or GNPS2)."""
    workflow = params.get("workflow", "").upper().replace("_", "-")
    if workflow.startswith("FEATURE-BASED-MOLECULAR-NETWORKING"):
        return FBMN
    if workflow.startswith(("METABOLOMICS-SNETS", "CLASSICAL-NETWORKING")):
        return CLASSIC
    return None


def detect_classic_filters(spectra):
    """(window, precursor) filters visible in already-filtered classic spectra.

    `spectra`: iterable of (m/z-sorted peaks, precursor m/z).  A filter counts
    as applied when no spectrum holds a peak it would have removed.
    """
    window = precursor = True
    for peaks, prec in spectra:
        if not peaks.shape[0]:
            continue
        mz = peaks[:, 0]
        if precursor and np.any((mz > prec - CLASSIC_PRECURSOR_BELOW)
                                & (mz < prec + CLASSIC_PRECURSOR_ABOVE)):
            precursor = False
        if window and sliding_window_filter(peaks).shape[0] < peaks.shape[0]:
            window = False
        if not (window or precursor):
            break
    return window, precursor


def filter_settings(params, kind=None):
    """Keyword arguments of preprocess() matching a GNPS job's parameters."""
    kind = kind or workflow_kind(params)
    if kind == FBMN:
        on = params.get("FILTER_PRECURSOR_WINDOW", "1") == "1"
        return {"kind": FBMN, "window": on, "precursor": on}
    if kind == CLASSIC:
        return {"kind": CLASSIC,
                "window": params.get("WINDOW_FILTER", "1") == "1",
                "precursor": params.get("FILTER_PRECURSOR_WINDOW", "1") == "1"}
    raise ValueError(f"unsupported GNPS workflow: {params.get('workflow')!r}")


def matching_settings(params):
    """Peak matching parameters of a GNPS job, classical MN and FBMN alike.

    {"tolerance": fragment tolerance (Da), "min_matched_peaks": int,
    "min_cosine": float}, read from the GNPS1 parameter names (GNPS2 ones are
    mapped onto them by read_gnps2_params).  A missing or unreadable value is
    None, so the caller decides the fallback.
    """
    def number(key, cast):
        try:
            return cast(float(params[key]))
        except (KeyError, TypeError, ValueError):
            return None
    return {"tolerance": number("tolerance.Ion_tolerance", float),
            "min_matched_peaks": number("MIN_MATCHED_PEAKS", int),
            "min_cosine": number("PAIRS_MIN_COSINE", float)}


def preprocess(peaks, precursor_mz, kind=CLASSIC, window=True, precursor=True,
               mz_decimals=None,
               precursor_window=(CLASSIC_PRECURSOR_BELOW, CLASSIC_PRECURSOR_ABOVE)):
    """Apply one GNPS flavour of peak filtering to an m/z-sorted (n, 2) array.

    `precursor_window` (below, above) only applies to the classic flavour.
    `mz_decimals` rounds m/z afterwards, as GNPS does when writing its MGF.
    """
    if kind == FBMN:
        if window:
            peaks = bucket_window_filter(peaks)
        if precursor:
            peaks = fbmn_precursor_filter(peaks, precursor_mz)
    else:
        if window:
            peaks = sliding_window_filter(peaks)
        if precursor:
            peaks = classic_precursor_filter(peaks, precursor_mz, *precursor_window)
    if mz_decimals is not None and peaks.size:
        peaks = np.column_stack((np.round(peaks[:, 0], mz_decimals), peaks[:, 1]))
    return peaks
