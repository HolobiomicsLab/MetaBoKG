#!/usr/bin/env python3
"""Compare matched-file counts between summary.md and the reference per-task
matching CSVs (ground truth) in the matching/ folder.

Usage:
    python3 compare_summaries.py

Run from anywhere; paths are resolved relative to this script's location.
"""
import csv
import os

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

SUMMARY = os.path.join(SCRIPT_DIR, "summary.md")
REFERENCE_DIR = os.path.join(SCRIPT_DIR, "matching")

SKIP_TASKS = {  # human corrected
    "d477f360ddb344a593b935624782d8eb",
    "df71854c6e644b979228d96b521a490b",
    "8156bf469f1e4b8a8fe602b9b1d5c635",
}


def parse_summary(path):
    """Parse a summary.md table into {(task_id, pmid): {...}}."""
    rows = {}
    order = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line.startswith("|") or line.startswith("|---"):
                continue
            cols = [c.strip() for c in line.split("|")[1:-1]]
            if len(cols) < 7 or cols[0].lower() == "task id":
                continue
            task_id = cols[0].strip("`")
            pmid = cols[1]
            try:
                n_meta = int(cols[3])
                n_src = int(cols[4])
                n_match = int(cols[5])
            except ValueError:
                continue
            key = (task_id, pmid)
            rows[key] = dict(recon=cols[2], n_meta=n_meta, n_src=n_src, n_match=n_match)
            order.append(key)
    return rows, order


def reference_matched(task_id, reference_dir):
    """Count the distinct source files matched in the task's matching CSV.

    Counted on `mzml`, not on rows: a source file that occurs in several of the
    capsule's collections is written once per collection, and it is still one
    matched file.
    """
    for fn in os.listdir(reference_dir):
        if fn.endswith(f"_{task_id}.csv"):
            path = os.path.join(reference_dir, fn)
            matched = set()
            with open(path, newline="") as f:
                reader = csv.reader(f)
                header = next(reader)
                fi = header.index("filename")
                bi = header.index("mzml")
                for row in reader:
                    if len(row) > max(fi, bi) and row[fi].strip():
                        matched.add(row[bi])
            return len(matched)
    return None


def main():
    summary, order = parse_summary(SUMMARY)

    header = f"{'Task ID':>10} {'PMID':>10} | {'summary':>7} {'reference':>9} | {'summary-reference':>17}"
    print(header)
    print("-" * len(header))

    total_summary = total_reference = 0
    compared = 0
    missing_reference = []

    for task_id, pmid in order:
        # if task_id in SKIP_TASKS:
        #     continue
        s = summary[(task_id, pmid)]
        reference = reference_matched(task_id, REFERENCE_DIR)
        if reference is None:
            missing_reference.append((task_id, pmid))
            continue

        total_summary += s["n_match"]
        total_reference += reference
        compared += 1

        print(
            f"{task_id[:8]:>10} {pmid:>10} | {s['n_match']:>7} {reference:>9} "
            f"| {s['n_match'] - reference:>+17}"
        )

    print()
    if missing_reference:
        print(f"No matching CSV found for {len(missing_reference)} task(s): {missing_reference}")
    print(f"Tasks compared: {compared}")
    print(f"Total summary matched:   {total_summary}")
    print(f"Total reference matched: {total_reference}")
    print(f"Sum(summary-reference):  {total_summary - total_reference:+d}")


if __name__ == "__main__":
    main()
