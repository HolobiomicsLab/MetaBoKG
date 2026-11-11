#!/usr/bin/env python3
"""Find the mzML/mzXML scans behind the spectra of many GNPS tasks at once.

Every task is searched by spectral similarity: feature-based and classical
molecular networking alike, by matchms' greedy cosine behind a binned
upper-bound pre-filter.  The GNPS peak
filters of the task's workflow are reproduced (see gnps_filters.py) and hits must share the
query's precursor m/z within --precursor-tol.

Tasks are grouped by MassIVE accession so each dataset on disk is parsed exactly
once, no matter how many GNPS tasks point at it.  Reference files are streamed
one at a time instead of being loaded up front: the datasets run to hundreds of
GB, so only the (small) query side is held in memory for the whole run.
"""
import argparse
import csv
import json
import heapq
import multiprocessing as mp
import os
import sys
import time
from collections import defaultdict

import numpy as np
import pyteomics.mgf as pymgf
from tqdm import tqdm

import gnps_filters

from find_similar_spectrum import (
    QueryIndex,
    _peaks_array,
    _score_pairs,
    _warm_up_jit,
    read_spectrum_file,
)
import find_similar_spectrum as fss

SPECTRUM_EXT = (".mzml", ".mzxml")
# A task's own spectra sit either directly in the task directory or in its
# spectra/ subdirectory, never both.  Any other MGF in the tree belongs to the
# job's inputs or to the reference libraries it was run against, and must not be
# used as a query.
QUERY_MGF_DIRS = ("", "spectra")


def find_query_mgf(task_dir):
    """The one MGF holding this task's own spectra, or None."""
    for sub in QUERY_MGF_DIRS:
        directory = os.path.join(task_dir, sub) if sub else task_dir
        try:
            names = sorted(f for f in os.listdir(directory)
                           if f.lower().endswith(".mgf"))
        except OSError:
            continue
        if names:
            return os.path.join(directory, names[0])
    return None


def list_reference_files(dataset_dir):
    files = []
    for root, _, names in os.walk(dataset_dir):
        for n in names:
            if n.lower().endswith(SPECTRUM_EXT):
                files.append(os.path.join(root, n))
    files.sort()
    return files


def index_task_dirs(gnps_root):
    """task_id -> directory. The CSV's pmid does not always match the folder."""
    found = {}
    for pmid in sorted(os.listdir(gnps_root)):
        pmid_dir = os.path.join(gnps_root, pmid)
        if not os.path.isdir(pmid_dir):
            continue
        for task_id in sorted(os.listdir(pmid_dir)):
            task_dir = os.path.join(pmid_dir, task_id)
            if os.path.isdir(task_dir):
                found.setdefault(task_id, task_dir)
    return found


def read_jobs(csv_path, gnps_root, massive_root):
    """Rows of the job CSV expanded into deduplicated (massive_id, task_id) items."""
    task_dirs = index_task_dirs(gnps_root)
    jobs, seen = [], set()
    with open(csv_path, newline="") as fh:
        for row in csv.DictReader(fh):
            task_id = (row.get("task_id") or "").strip()
            pmid = (row.get("pmid") or "").strip()
            if not task_id:
                continue
            for massive_id in (x.strip() for x in (row.get("massive_ids") or "").split("|")):
                # The same task/dataset pair is listed once per citing paper.
                if not massive_id or (massive_id, task_id) in seen:
                    continue
                seen.add((massive_id, task_id))
                jobs.append(
                    {
                        "massive_id": massive_id,
                        "task_id": task_id,
                        "pmid": pmid,
                        "task_dir": task_dirs.get(task_id),
                        "dataset_dir": os.path.join(massive_root, massive_id),
                    }
                )
    return jobs


# --------------------------------------------------------------------------- #
# Queries
# --------------------------------------------------------------------------- #

def load_query_mgf(path):
    """(peaks, scans, precursor m/z) for every usable spectrum in an MGF."""
    out = []
    with pymgf.MGF(path, convert_arrays=1, read_charges=False) as reader:
        for spec in reader:
            mz = spec.get("m/z array")
            if mz is None or len(mz) == 0:
                continue
            params = spec.get("params", {})
            scans = params.get("scans")
            if scans is None:
                title = params.get("title")
                if title is None:
                    continue
                scans = title
            pepmass = params.get("pepmass")
            prec = pepmass[0] if isinstance(pepmass, (tuple, list)) else pepmass
            if prec is None or not float(prec) > 0:
                continue
            out.append((_peaks_array(mz, spec["intensity array"]), str(scans),
                        float(prec)))
    return out


# --------------------------------------------------------------------------- #
# Scoring one dataset
#
# A dataset can be cited by tasks of different workflows, so its queries are
# split into groups sharing one method and one set of peak filters:
#   * FBMN tasks       -> cosine; the exported MGF is unfiltered, so GNPS' FBMN
#                         filters are applied to queries and references alike.
#   * classic MN tasks -> cosine; the MGF was filtered by main_specnets, so
#                         only the references are filtered.  Exception:
#                         METABOLOMICS-SNETS-MZMINE exports an unfiltered MGF,
#                         so its queries get the classical filters too.
# Every reference file is parsed once and scored against every group.
# --------------------------------------------------------------------------- #

COSINE = "cosine"
# METABOLOMICS-SNETS-MZMINE (the GNPS1 FBMN predecessor) runs main_specnets, so
# it uses the classical filters, but its spectra/specs_ms.mgf is the MZmine
# input, unfiltered: on all 11 tasks downloaded, detect_classic_filters() finds
# neither filter although params.xml switches both on.  Its queries are
# therefore filtered like the references.
UNFILTERED_CLASSIC_WORKFLOWS = {"METABOLOMICS-SNETS-MZMINE"}
FILTER_QUERIES = "filter_queries"
MATCHMS = "matchms"

_GROUPS = None
_ARGS = None


def task_plan(task_dir):
    """(method, filter settings, query MGF, skip reason, filters detected) for a task.

    FBMN and classical MN tasks are both scored by cosine.

    GNPS1 tasks carry params.xml and export their spectra as described in
    find_query_mgf().  GNPS2 tasks carry job_parameters.yaml and keep their
    spectra in nf_output/clustering/specs_ms.mgf: the unfiltered, reformatted
    upload for FBMN (inputspectra/ only links to the GNPS server), the
    main_specnets output for classical networking.
    """
    params_xml = os.path.join(task_dir, "params.xml")
    params_yaml = os.path.join(task_dir, "job_parameters.yaml")
    if os.path.exists(params_xml):
        params = gnps_filters.read_gnps_params(params_xml)
        gnps2 = False
    elif os.path.exists(params_yaml):
        params = gnps_filters.read_gnps2_params(params_yaml)
        gnps2 = True
    else:
        return None, None, None, "no params.xml / job_parameters.yaml in task", False
    kind = gnps_filters.workflow_kind(params)
    if kind is None:
        return None, None, None, f"unsupported workflow {params.get('workflow') or '?'}", False

    if gnps2:
        mgf = os.path.join(task_dir, "nf_output", "clustering", "specs_ms.mgf")
        if not os.path.exists(mgf):
            mgf = None
    else:
        mgf = find_query_mgf(task_dir)
    if mgf is None:
        return None, None, None, "no query MGF in task", False

    settings = gnps_filters.filter_settings(params)
    if kind == gnps_filters.FBMN:
        return COSINE, settings, mgf, None, False
    if params.get("workflow", "").upper() in UNFILTERED_CLASSIC_WORKFLOWS:
        settings[FILTER_QUERIES] = True
        return COSINE, settings, mgf, None, False
    detected = gnps2 and not ({params["WINDOW_FILTER"], params["FILTER_PRECURSOR_WINDOW"]}
                              <= {"0", "1"})
    if detected:
        # Flags such as yes/no do not say what main_specnets did; the filtered
        # MGF does.
        spectra = [(peaks, prec) for peaks, _, prec in load_query_mgf(mgf)]
        settings["window"], settings["precursor"] = \
            gnps_filters.detect_classic_filters(spectra)
    return COSINE, settings, mgf, None, detected


class CosineGroup:
    def __init__(self, settings, queries, tol, threshold, precursor_tol,
                 precursor_unit, mz_power=0.0, intensity_power=1.0):
        """`queries`: list of (global query index, peaks, precursor m/z).

        Queries are filtered like the references only for FBMN: a classical MN
        MGF was already filtered by main_specnets.  Scored by matchms' greedy
        cosine.
        """
        filter_queries = (settings.get("kind") == gnps_filters.FBMN
                          or settings.get(FILTER_QUERIES, False))
        settings = {k: v for k, v in settings.items() if k != FILTER_QUERIES}
        self.settings = settings
        kept = []
        for idx, peaks, prec in queries:
            if filter_queries:
                peaks = gnps_filters.preprocess(peaks, prec, **settings)
            if peaks.shape[0]:
                kept.append((idx, peaks, prec))
        self.query_ids = np.array([k[0] for k in kept], dtype=np.int64)
        self.index = None
        if kept:
            self.index = QueryIndex([k[1] for k in kept], tol, mz_power,
                                    intensity_power, threshold,
                                    query_precursors=[k[2] for k in kept],
                                    precursor_tol=precursor_tol,
                                    precursor_unit=precursor_unit)

    def prepare(self, records):
        """The references of one file, filtered: [(peaks, precursor m/z, scan)]."""
        refs = []
        for peaks, prec, scan in records:
            peaks = gnps_filters.preprocess(peaks, prec, **self.settings)
            if peaks.shape[0]:
                refs.append((peaks, prec, scan))
        return refs

    def score(self, records, threshold, tol, min_matched):
        if self.index is None:
            return []
        refs = self.prepare(records)
        if not refs:
            return []
        ref_peaks = [r[0] for r in refs]
        idx = self.index
        hits = []
        # _score_pairs takes its inputs from the module global; the query peaks
        # come from the index, which every worker inherits copy-on-write.
        fss._STATE = (ref_peaks, idx.query_peaks, tol, idx.mz_power,
                      idx.intensity_power, threshold)
        try:
            for rows, cols in idx.candidates(ref_peaks, [r[1] for r in refs]):
                _, matches = _score_pairs(list(zip(rows.tolist(), cols.tolist())))
                for ref_idx, query_idx, value, n_matched in matches:
                    if n_matched < min_matched:
                        continue
                    _, prec, scan = refs[ref_idx]
                    hits.append((scan, int(self.query_ids[query_idx]), value,
                                 n_matched, prec))
        finally:
            fss._STATE = None
        return hits


def _process_reference_file(path):
    """Parse one reference file and return its hits against every group."""
    threshold, tol, min_matched = _ARGS
    try:
        records = list(read_spectrum_file(path))
    except Exception as exc:  # a truncated or malformed file must not kill the run
        return path, None, f"{type(exc).__name__}: {exc}"
    hits = []
    for group in _GROUPS:
        hits.extend(group.score(records, threshold, tol, min_matched))
    return path, hits, None


def score_dataset(dataset_dir, groups, tol, threshold, num_workers, label="",
                  min_matched=1, max_hits_per_query=None):
    """Score every reference file of one MassIVE dataset against all groups.

    Hits are kept as a bounded per-query heap so a 200 GB dataset cannot blow up
    memory (or the output file) just because a few queries match everywhere.
    """
    global _GROUPS, _ARGS
    files = list_reference_files(dataset_dir)
    if not files:
        return {}, {"files": 0, "failed": 0, "bytes": 0, "errors": [], "hits": 0}

    _warm_up_jit(tol, 0.0, 1.0)
    _GROUPS = groups
    _ARGS = (threshold, tol, min_matched)
    sizes = {f: os.path.getsize(f) for f in files}
    total_bytes = sum(sizes.values())
    best = defaultdict(list)   # query_idx -> heap of (score, matched, file, scan, prec)
    failed, n_hits = [], 0

    def add(query_idx, value, n_matched, rel, scan, prec):
        nonlocal n_hits
        n_hits += 1
        entry = (value, n_matched, rel, str(scan), float(prec))
        heap = best[query_idx]
        if max_hits_per_query and len(heap) >= max_hits_per_query:
            heapq.heappushpop(heap, entry)
        else:
            heapq.heappush(heap, entry)

    try:
        workers = max(1, min(num_workers, len(files)))
        with mp.get_context("fork").Pool(workers) as pool:
            with tqdm(total=total_bytes, unit="B", unit_scale=True,
                      desc=label or os.path.basename(dataset_dir)) as bar:
                for path, file_hits, error in pool.imap_unordered(
                    _process_reference_file, files, chunksize=1
                ):
                    bar.update(sizes[path])
                    if error is not None:
                        failed.append((os.path.basename(path), error))
                        continue
                    rel = os.path.relpath(path, dataset_dir)
                    for scan, query_idx, value, n_matched, prec in file_hits:
                        add(query_idx, value, n_matched, rel, scan, prec)
    finally:
        _GROUPS = _ARGS = None
    return best, {"files": len(files), "failed": len(failed), "bytes": total_bytes,
                  "errors": failed[:20], "hits": n_hits}


# --------------------------------------------------------------------------- #
# Driver
# --------------------------------------------------------------------------- #

def output_path(out_dir, massive_id, task_id):
    return os.path.join(out_dir, massive_id, f"{task_id}.json")


SUMMARY_FIELDS = ["massive_id", "task_id", "pmid", "status", "reason", "method",
                  "n_query_spectra", "n_matched_queries", "n_hits",
                  "n_reference_files", "n_failed_files", "dataset_gb",
                  "output_json", "updated_at"]


def summary_from_output(path):
    """Summary fields recovered from a per-task result file already on disk."""
    try:
        with open(path) as fh:
            payload = json.load(fh)
    except (OSError, ValueError):
        return None
    method = payload.get("method", "")
    return {"method": method,
            "n_query_spectra": payload.get("n_query_spectra", ""),
            "n_matched_queries": payload.get("n_matched_queries", ""),
            "n_hits": sum(len(h) for h in payload.get("matches", {}).values()),
            "n_reference_files": payload.get("n_reference_files", ""),
            "n_failed_files": payload.get("n_failed_files", "")}


def write_summary(path, summary):
    """Rewrite the whole summary CSV atomically, so it is readable mid-run."""
    tmp = path + ".tmp"
    with open(tmp, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=SUMMARY_FIELDS, extrasaction="ignore")
        w.writeheader()
        for key in sorted(summary):
            w.writerow(summary[key])
    os.replace(tmp, path)


def write_combined_json(path, out_dir, summary):
    """Stream every per-task result of the summary into one JSON list."""
    tmp = path + ".tmp"
    n = 0
    with open(tmp, "w") as fh:
        fh.write("[\n")
        for key in sorted(summary):
            row = summary[key]
            if row["status"] != "done":
                continue
            try:
                with open(output_path(out_dir, *key)) as src:
                    payload = json.load(src)
            except (OSError, ValueError) as exc:
                print(f"  ! combined json: cannot read {key}: {exc}", file=sys.stderr)
                continue
            if n:
                fh.write(",\n")
            json.dump(payload, fh, separators=(",", ":"))
            n += 1
        fh.write("\n]\n")
    os.replace(tmp, path)
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jobs-csv",
                    default="/home/matthieu/Documents/ICN/MetaBoKG/data_retriever/job_massive_llm.csv")
    ap.add_argument("--gnps-root",
                    default="/home/matthieu/Documents/ICN/MetaBoKG/data_retriever/gnps_jobs")
    ap.add_argument("--massive-root", default="/media/matthieu/Crucial X10/massive_downloads")
    ap.add_argument("--out-dir", default="similarity_results")
    ap.add_argument("--task-id", action="append", default=[],
                    help="Only these task ids (repeatable). Default: every task in the CSV.")
    ap.add_argument("--task-id-file",
                    help="File with one task id per line (blank lines and #comments "
                         "ignored); combined with any --task-id given.")
    ap.add_argument("--massive-id", action="append", default=[],
                    help="Only these MassIVE accessions (repeatable).")
    ap.add_argument("--tol", type=float, default=0.01)
    ap.add_argument("--score-threshold", type=float, default=0.9)
    ap.add_argument("--precursor-tol", type=float, default=0.02,
                    help="Max precursor m/z difference between query and hit "
                         "(unit set by --precursor-unit). Default: 0.02 Da.")
    ap.add_argument("--precursor-unit", choices=("da", "ppm"), default="da")
    ap.add_argument("--no-precursor-filter", action="store_true",
                    help="Do not require matching precursor m/z.")
    ap.add_argument("--first-massive-ids", type=int, default=None,
                    help="Only the first N distinct MassIVE ids of the CSV, in "
                         "file order.")
    ap.add_argument("--workers", type=int, default=os.cpu_count())
    ap.add_argument("--limit", type=int, default=None,
                    help="Stop after this many datasets (for a trial run).")
    ap.add_argument("--max-query-spectra", type=int, default=200_000,
                    help="Skip a task whose MGF is larger than this (memory guard).")
    ap.add_argument("--min-matched-peaks", type=int, default=6,
                    help="Discard hits built on fewer matched peaks than this. "
                         "A 0.9 cosine off a single peak is noise; 1 keeps every "
                         "hit the original script reported.")
    ap.add_argument("--max-hits-per-query", type=int, default=100,
                    help="Keep only the N best-scoring reference scans per query "
                         "spectrum. Unlimited by default.")
    ap.add_argument("--intensity-power", type=float, default=1.0,
                    help="Exponent applied to intensities before normalising. "
                         "Default: 1.0 (matchms CosineGreedy's default).")
    ap.add_argument("--overwrite", action="store_true",
                    help="Recompute tasks that already have an output file.")
    ap.add_argument("--dry-run", action="store_true",
                    help="Report what would run, and why anything is skipped.")
    ap.add_argument("--inventory",
                    help="Write the runnable plan as CSV to this path and exit, "
                         "so tasks can be picked from a sortable table.")
    ap.add_argument("--summary-csv", default=None,
                    help="Status of every task/dataset pair, rewritten after each "
                         "dataset. Default: <out-dir>/summary.csv")
    ap.add_argument("--combined-json", default=None,
                    help="All per-task results merged into one file at the end. "
                         "Default: <out-dir>/all_matches.json")
    args = ap.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)
    summary_csv = args.summary_csv or os.path.join(args.out_dir, "summary.csv")
    combined_json = args.combined_json or os.path.join(args.out_dir, "all_matches.json")

    jobs = read_jobs(args.jobs_csv, args.gnps_root, args.massive_root)
    selected = list(args.task_id)
    if args.task_id_file:
        with open(args.task_id_file) as fh:
            selected += [ln.strip() for ln in fh
                         if ln.strip() and not ln.startswith("#")]
    if selected:
        wanted = set(selected)
        unknown = wanted - {j["task_id"] for j in jobs}
        if unknown:
            print(f"  warning: {len(unknown)} requested task id(s) are not in the "
                  f"CSV: {sorted(unknown)[:5]}", file=sys.stderr)
        jobs = [j for j in jobs if j["task_id"] in wanted]
    if args.massive_id:
        wanted = set(args.massive_id)
        jobs = [j for j in jobs if j["massive_id"] in wanted]
    if args.first_massive_ids:
        first = list(dict.fromkeys(j["massive_id"] for j in jobs))
        wanted = set(first[:args.first_massive_ids])
        jobs = [j for j in jobs if j["massive_id"] in wanted]
    precursor_tol = None if args.no_precursor_filter else args.precursor_tol
    intensity_power = args.intensity_power

    # Group by dataset so each one is parsed once for all of its tasks.
    grouped = defaultdict(list)
    skipped = defaultdict(list)
    dataset_files = {}
    summary = {}

    def record(job, status, reason="", **fields):
        key = (job["massive_id"], job["task_id"])
        row = summary.setdefault(key, {"massive_id": key[0], "task_id": key[1],
                                       "pmid": job["pmid"]})
        files = dataset_files.get(job["massive_id"])
        if files:
            row["dataset_gb"] = f"{sum(os.path.getsize(f) for f in files)/1e9:.3f}"
        row.update(status=status, reason=reason,
                   updated_at=time.strftime("%Y-%m-%d %H:%M:%S"), **fields)
        if status == "done":
            row["output_json"] = os.path.relpath(
                output_path(args.out_dir, *key), args.out_dir)

    def skip(job, reason, status="skipped"):
        skipped[reason].append(job)
        record(job, status, reason, method=job.get("method", ""))

    for job in jobs:
        if not os.path.isdir(job["dataset_dir"]):
            skip(job, "MassIVE dataset not downloaded")
            continue
        if job["massive_id"] not in dataset_files:
            dataset_files[job["massive_id"]] = list_reference_files(job["dataset_dir"])
        if not dataset_files[job["massive_id"]]:
            skip(job, "MassIVE dataset has no mzML/mzXML (no open raw data)")
            continue
        if job["task_dir"] is None:
            skip(job, "GNPS task not downloaded")
            continue
        try:
            method, settings, mgf, reason, detected = task_plan(job["task_dir"])
        except Exception as exc:  # e.g. an empty or truncated params.xml
            skip(job, f"unreadable GNPS task parameters ({type(exc).__name__}: {exc})",
                 status="failed")
            continue
        if method is None:
            skip(job, reason)
            continue
        job["method"], job["settings"] = method, settings
        job["filters_detected_from_mgf"] = detected
        out = output_path(args.out_dir, job["massive_id"], job["task_id"])
        previous = (None if args.overwrite or not os.path.exists(out)
                    else summary_from_output(out))
        # Any cosine result already on disk is kept: only --overwrite
        # recomputes it.  A result made with another method (old SPLASH runs)
        # is recomputed.
        if previous is not None and previous["method"] == method:
            skipped["already done"].append(job)
            record(job, "done", "already done in an earlier run", **previous)
            continue
        job["mgf"] = mgf
        grouped[job["massive_id"]].append(job)
        record(job, "pending", method=method)
    if not (args.dry_run or args.inventory):
        write_summary(summary_csv, summary)

    sizes = {m: sum(os.path.getsize(f) for f in dataset_files[m]) for m in grouped}
    # Smallest datasets first: cheap results land early and a long run can be
    # interrupted without losing much.
    order = sorted(grouped, key=sizes.get)
    if args.limit:
        order = order[:args.limit]

    total_pairs = sum(len(grouped[m]) for m in order)
    print(f"{total_pairs} task/dataset pairs over {len(order)} datasets, "
          f"{sum(sizes[m] for m in order)/1e12:.2f} TB to parse "
          f"({len(grouped)} datasets available before --limit)")
    for reason, items in sorted(skipped.items()):
        print(f"  skipped, {reason}: {len(items)}")
        for job in items[:10]:
            print(f"      {job['massive_id']} {job['task_id']}")
    if args.inventory:
        with open(args.inventory, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["massive_id", "task_id", "pmid", "method", "dataset_gb",
                        "n_reference_files", "n_tasks_sharing_dataset", "query_mgf"])
            for m in order:
                for job in grouped[m]:
                    w.writerow([m, job["task_id"], job["pmid"], job["method"],
                                f"{sizes[m]/1e9:.3f}", len(dataset_files[m]),
                                len(grouped[m]),
                                os.path.relpath(job["mgf"], args.gnps_root)])
        print(f"wrote {args.inventory}")
        return
    if args.dry_run:
        for m in order:
            print(f"  {m}  {sizes[m]/1e9:7.2f} GB  {len(dataset_files[m]):5d} files  "
                  f"tasks={' '.join(j['task_id'] + ':' + j['method'] for j in grouped[m])}")
        return

    print(f"similarity: scorer={MATCHMS}, "
          f"intensity power={intensity_power}")
    started = time.time()
    for n, massive_id in enumerate(order, 1):
        group = grouped[massive_id]
        os.makedirs(os.path.join(args.out_dir, massive_id), exist_ok=True)

        # Queries of all tasks on this dataset, split by method and filters.
        query_meta, group_queries = [], defaultdict(list)
        for job in group:
            try:
                loaded = load_query_mgf(job["mgf"])
            except Exception as exc:
                # Leave no output file, so a later run retries this task instead
                # of treating it as done.
                print(f"  ! {job['task_id']}: unreadable MGF ({exc})", file=sys.stderr)
                record(job, "failed", f"unreadable query MGF ({type(exc).__name__}: {exc})",
                       method=job["method"])
                continue
            if len(loaded) > args.max_query_spectra:
                print(f"  ! {job['task_id']}: {len(loaded)} query spectra exceeds "
                      f"--max-query-spectra, skipped", file=sys.stderr)
                record(job, "skipped", f"{len(loaded)} query spectra exceeds "
                       f"--max-query-spectra ({args.max_query_spectra})",
                       method=job["method"], n_query_spectra=len(loaded))
                continue
            if not loaded:
                record(job, "skipped", "query MGF holds no usable spectrum",
                       method=job["method"], n_query_spectra=0)
                continue
            job["n_queries"] = len(loaded)
            key = (job["method"], json.dumps(job["settings"], sort_keys=True))
            for peaks, scans, prec in loaded:
                group_queries[key].append((len(query_meta), peaks, prec))
                query_meta.append((job["task_id"], scans, prec))
        if not query_meta:
            print(f"[{n}/{len(order)}] {massive_id}: no usable queries, skipped")
            write_summary(summary_csv, summary)
            continue

        groups = []
        for (_, settings_key), queries in group_queries.items():
            settings = json.loads(settings_key)
            groups.append(CosineGroup(settings, queries, args.tol,
                                      args.score_threshold, precursor_tol,
                                      args.precursor_unit,
                                      intensity_power=intensity_power))

        methods = "+".join(sorted({j["method"] for j in group if "n_queries" in j}))
        label = f"[{n}/{len(order)}] {massive_id} ({len(query_meta)} queries, {methods})"
        try:
            best, stats = score_dataset(
                group[0]["dataset_dir"], groups, args.tol, args.score_threshold,
                args.workers, label=label, min_matched=args.min_matched_peaks,
                max_hits_per_query=args.max_hits_per_query,
            )
        except Exception as exc:  # one broken dataset must not end the run
            print(f"{label}: failed ({type(exc).__name__}: {exc})", file=sys.stderr)
            for job in group:
                if "n_queries" in job:
                    record(job, "failed", f"scoring error ({type(exc).__name__}: {exc})",
                           method=job["method"], n_query_spectra=job["n_queries"])
            write_summary(summary_csv, summary)
            continue

        per_task = {job["task_id"]: {} for job in group}
        for query_idx, heap in best.items():
            task_id, scans, _ = query_meta[query_idx]
            hits = [{"file": rel, "scan": scan, "precursor_mz": prec,
                     "score": round(value, 4), "matched": n_matched}
                    for value, n_matched, rel, scan, prec in heap]
            per_task[task_id][scans] = hits
        for job in group:
            if "n_queries" not in job:
                continue
            results = per_task[job["task_id"]]
            for key in results:
                results[key].sort(key=lambda x: (-x.get("score", 1.0), str(x["file"]),
                                                 str(x["scan"])))
            payload = {
                "task_id": job["task_id"], "pmid": job["pmid"],
                "massive_id": massive_id, "query_mgf": os.path.relpath(
                    job["mgf"], args.gnps_root),
                "method": job["method"], "peak_filters": job["settings"],
                "peak_filters_detected_from_mgf": job["filters_detected_from_mgf"],
                "precursor_tolerance": precursor_tol,
                "precursor_unit": args.precursor_unit,
                "n_query_spectra": job["n_queries"],
                "n_reference_files": stats["files"],
                "n_failed_files": stats["failed"],
                "max_hits_per_query": args.max_hits_per_query,
                **({"tolerance": args.tol, "score_threshold": args.score_threshold,
                    "min_matched_peaks": args.min_matched_peaks,
                    "scorer": MATCHMS, "intensity_power": intensity_power}
                   if job["method"] == COSINE else {}),
                "n_matched_queries": len(results),
                "matches": results,
            }
            with open(output_path(args.out_dir, massive_id, job["task_id"]), "w") as fh:
                json.dump(payload, fh, separators=(",", ":"))
            all_failed = stats["files"] and stats["failed"] == stats["files"]
            record(job, "failed" if all_failed else "done",
                   "every reference file failed to parse" if all_failed else
                   (f"{stats['failed']} reference file(s) failed to parse"
                    if stats["failed"] else ""),
                   method=job["method"], n_query_spectra=job["n_queries"],
                   n_matched_queries=len(results),
                   n_hits=sum(len(h) for h in results.values()),
                   n_reference_files=stats["files"], n_failed_files=stats["failed"])
        write_summary(summary_csv, summary)
        matched = sum(len(per_task[j['task_id']]) for j in group if 'n_queries' in j)
        print(f"{label}: {stats['files']} files "
              f"({stats['bytes']/1e9:.1f} GB), {stats['failed']} failed, "
              f"{matched} queries matched, {stats['hits']} hits, "
              f"{time.time()-started:.0f}s elapsed")
        if stats["errors"]:
            for name, err in stats["errors"][:3]:
                print(f"    ! {name}: {err}", file=sys.stderr)

    write_summary(summary_csv, summary)
    counts = defaultdict(int)
    for row in summary.values():
        counts[row["status"]] += 1
    print(f"summary: {dict(counts)} -> {summary_csv}")
    n = write_combined_json(combined_json, args.out_dir, summary)
    print(f"combined json: {n} task results -> {combined_json}")


if __name__ == "__main__":
    main()
