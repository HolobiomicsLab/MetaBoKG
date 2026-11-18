"""Run the MetaBoKG competency questions against a SPARQL endpoint, save CSVs.

The competency questions live as self-contained SPARQL files in mapping/CQ/
(each with the natural-language question in a leading ``#`` comment block,
the shared prefix set, and the query body). This script executes every
``mapping/CQ/*.rq`` file against the endpoint and writes one CSV per query.

Default endpoint is the Virtuoso instance from docker-compose.virtuoso.yml at
http://localhost:8890/sparql (override with --endpoint or SPARQL_ENDPOINT).
Loading is done by mapping/load_to_virtuoso.py — this script only queries.

Results land under mapping/CQ/results/{id}.csv.
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from pathlib import Path

import requests

REPO_ROOT = Path(__file__).resolve().parent.parent
CQ_DIR = REPO_ROOT / "mapping" / "CQ"
CQ_OUTPUT_DIR = CQ_DIR / "results"
DEFAULT_ENDPOINT = "http://localhost:8890/sparql"


# ---------------------------------------------------------------------------
# SPARQL helpers
# ---------------------------------------------------------------------------

def run_query(endpoint: str, sparql: str, timeout: float) -> tuple[str, float, dict, str]:
    """POST a SPARQL query; return (status, elapsed_seconds, data, detail).

    status is one of: ok | timeout | error.
    """
    t0 = time.monotonic()
    try:
        r = requests.post(
            endpoint,
            data={"query": sparql},
            headers={"Accept": "application/sparql-results+json"},
            timeout=timeout,
        )
        r.raise_for_status()
        data = r.json()
        return "ok", time.monotonic() - t0, data, ""
    except requests.exceptions.ReadTimeout:
        return "timeout", timeout, {}, f"exceeded {timeout:.0f}s"
    except requests.RequestException as e:
        return "error", time.monotonic() - t0, {}, str(e)[:200]
    except ValueError as e:  # noqa: BLE001  (bad JSON)
        return "error", time.monotonic() - t0, {}, str(e)[:200]


# ---------------------------------------------------------------------------
# Pretty-print SPARQL JSON results as a small text table
# ---------------------------------------------------------------------------

def save_results_csv(name: str, result: dict, out_dir: Path) -> Path:
    """Write the JSON SPARQL results as a CSV file under out_dir/{name}.csv."""
    out_dir.mkdir(parents=True, exist_ok=True)
    head = result.get("head", {}).get("vars", [])
    rows = result.get("results", {}).get("bindings", [])
    out_path = out_dir / f"{name}.csv"
    with out_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(head)
        for r in rows:
            writer.writerow([r.get(v, {}).get("value", "") for v in head])
    return out_path


def print_results(name: str, result: dict, max_rows: int = 5) -> None:
    head = result.get("head", {}).get("vars", [])
    rows = result.get("results", {}).get("bindings", [])

    print(f"\n--- {name} ({len(rows)} row(s)) ---")
    if not rows:
        print("  (no results)")
        return

    def cell(binding: dict, var: str) -> str:
        b = binding.get(var)
        if b is None:
            return ""
        return str(b.get("value", ""))

    widths = {v: max(len(v), *(len(cell(r, v)) for r in rows[:max_rows])) for v in head}
    sep = "  "
    print(sep.join(v.ljust(widths[v]) for v in head))
    print(sep.join("-" * widths[v] for v in head))
    for r in rows[:max_rows]:
        print(sep.join(cell(r, v).ljust(widths[v]) for v in head))
    if len(rows) > max_rows:
        print(f"  ... ({len(rows) - max_rows} more rows truncated)")


def write_summary(rows: list[dict]) -> None:
    csv_path = CQ_OUTPUT_DIR / "cq_benchmark.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["cq", "status", "time_s"])
        writer.writeheader()
        for row in rows:
            writer.writerow(row)

    print("\n[info] summary written:")
    print(f"  {csv_path}")

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--endpoint",
        default=os.environ.get("SPARQL_ENDPOINT", DEFAULT_ENDPOINT),
        help=f"SPARQL endpoint URL (default: {DEFAULT_ENDPOINT}, env: SPARQL_ENDPOINT)",
    )
    parser.add_argument(
        "--only",
        nargs="*",
        metavar="ID",
        help="Run only these CQ ids (e.g. --only CQ1 CQ3 CQ8).",
    )
    parser.add_argument(
        "--timeout", type=float, default=1200.0,
        help="Per-query timeout in seconds",
    )
    parser.add_argument(
        "--rewrite", action="store_true",
        help="Rewrite output files if they already exist",
    )
    args = parser.parse_args()

    endpoint = args.endpoint
    print(f"[info] SPARQL endpoint: {endpoint}")

    files = sorted(CQ_DIR.glob("*.rq"))
    if args.only:
        wanted = set(args.only)
        files = [f for f in files if f.stem in wanted]
        missing = wanted - {f.stem for f in files}
        if missing:
            print(f"[warn] Unknown CQ ids ignored: {sorted(missing)}", file=sys.stderr)

    print(f"\n[info] Running {len(files)} competency queries (output dir: {CQ_OUTPUT_DIR}) ...")
    CQ_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    for rq in files:
        name = rq.stem
        if not args.rewrite and(CQ_OUTPUT_DIR / f"{name}.csv").exists():
            print(f"\n[{name}] SKIPPED (output file already exists)")
            continue

        sparql = rq.read_text(encoding="utf-8")
        status, elapsed, res, detail = run_query(endpoint, sparql, args.timeout)
        rows.append(
            {
                "cq": name,
                "status": status,
                "time_s": round(elapsed, 3),
            }
        )
        if status != "ok":
            print(f"\n[{name}] {status.upper()}: {detail}", file=sys.stderr)
            continue
        out_path = save_results_csv(name, res, CQ_OUTPUT_DIR)
        n_rows = len(res.get("results", {}).get("bindings", []))
        print(f"\n[{name}] executed in {elapsed:.2f}s -> {out_path} ({n_rows} rows)")
        print_results(name, res)

    write_summary(rows)

    return 0


if __name__ == "__main__":
    sys.exit(main())
