#!/usr/bin/env python3
"""Compare matched-file counts between the classic method's summary, our
new method's summary, and the reference per-task matching CSVs (ground truth).

Usage:
    python3 compare_summaries.py

Run from anywhere; paths are resolved relative to this script's location
(expects metadata_recon/ and a sibling metadata_recon_test/ directory).
"""
import csv
import os

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)

CLASSIC_SUMMARY = os.path.join(ROOT_DIR, "metadata_recon_test", "summary.md")  # classic method
OURS_SUMMARY = os.path.join(SCRIPT_DIR, "summary.md")                         # our method's reported summary
REFERENCE_DIR = os.path.join(SCRIPT_DIR, "matching")                          # our method's per-task CSVs (ground truth)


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

    Counted on `base`, not on rows: a file whose name occurs in several of the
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
                bi = header.index("base")
                for row in reader:
                    if len(row) > max(fi, bi) and row[fi].strip():
                        matched.add(row[bi])
            return len(matched)
    return None


def main():
    classic, classic_order = parse_summary(CLASSIC_SUMMARY)
    ours, _ = parse_summary(OURS_SUMMARY)
    common = [k for k in classic_order if k in ours]
    print(set(classic) - set(ours))

    header = f"{'Task ID':>10} {'PMID':>10} | {'classic':>7} {'ours':>6} {'reference':>9} | {'ours-classic':>12} {'classic-reference':>17} {'ours-reference':>14}"
    print(header)
    print("-" * len(header))

    total_classic = total_ours = total_reference = 0
    missing_reference = []

    for task_id, pmid in common:
        if task_id in ["d477f360ddb344a593b935624782d8eb","df71854c6e644b979228d96b521a490b","8156bf469f1e4b8a8fe602b9b1d5c635"]: ### human corrected
            continue
        c = classic[(task_id, pmid)]
        o = ours[(task_id, pmid)]
        reference = reference_matched(task_id, REFERENCE_DIR)
        if reference is None:
            missing_reference.append((task_id, pmid))
            continue

        total_classic += c["n_match"]
        total_ours += o["n_match"]
        total_reference += reference

        d_ours_classic = o["n_match"] - c["n_match"]
        d_classic_reference = c["n_match"] - reference
        d_ours_reference = o["n_match"] - reference
        print(
            f"{task_id[:8]:>10} {pmid:>10} | {c['n_match']:>7} {o['n_match']:>6} {reference:>9} "
            f"| {d_ours_classic:>+12} {d_classic_reference:>+17} {d_ours_reference:>+14}"
        )

    print()
    if missing_reference:
        print(f"No matching CSV found for {len(missing_reference)} task(s): {missing_reference}")
    print(f"Common tasks compared: {len(common) - len(missing_reference)}")
    print(f"Total classic matched:   {total_classic}")
    print(f"Total ours matched:      {total_ours}")
    print(f"Total reference matched: {total_reference}")
    print(f"Sum(ours-classic):     {total_ours - total_classic:+d}")
    print(f"Sum(classic-reference): {total_classic - total_reference:+d}")
    print(f"Sum(ours-reference):    {total_ours - total_reference:+d}")


if __name__ == "__main__":
    main()
