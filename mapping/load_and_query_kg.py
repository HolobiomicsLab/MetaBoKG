"""Run the MetaBoKG competency questions against a SPARQL endpoint, save CSVs.

Default endpoint is the Virtuoso instance from docker-compose.virtuoso.yml at
http://localhost:8890/sparql (override with --endpoint or SPARQL_ENDPOINT).
Loading is done by mapping/load_to_virtuoso.py — this script only queries.

Results land under CQ/{id}.csv.
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from pathlib import Path

import requests

CQ_OUTPUT_DIR = Path("CQ2")
DEFAULT_ENDPOINT = "http://localhost:8890/sparql"


SPARQL_PREFIXES = """
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
PREFIX MS: <http://purl.obolibrary.org/obo/MS_>
PREFIX SIO: <http://semanticscience.org/resource/SIO_>
PREFIX oboInOwl: <http://www.geneontology.org/formats/oboInOwl#>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX MSIO: <http://purl.obolibrary.org/obo/MSIO_>
PREFIX AFO: <http://purl.allotrope.org/ontologies/role#AFRL_>
PREFIX NCIT: <http://purl.obolibrary.org/obo/NCIT_>
PREFIX OBI: <http://purl.obolibrary.org/obo/OBI_>
PREFIX CHMO: <http://purl.obolibrary.org/obo/CHMO_>
PREFIX GENEPIO: <http://purl.obolibrary.org/obo/GENEPIO_>
PREFIX EFO: <http://www.ebi.ac.uk/efo/EFO_>
PREFIX CHEBI: <http://purl.obolibrary.org/obo/CHEBI_>
PREFIX NCBITaxon: <http://purl.obolibrary.org/obo/NCBITaxon_>
PREFIX NCBITaxRank: <http://purl.obolibrary.org/obo/TAXRANK_>
PREFIX ENVO: <http://purl.obolibrary.org/obo/ENVO_>
PREFIX CID: <https://pubchem.ncbi.nlm.nih.gov/rest/rdf/compound/CID>
PREFIX NPC: <https://w3id.org/emi/npc#>
PREFIX OWL: <http://www.w3.org/2002/07/owl#>
PREFIX dcat: <http://www.w3.org/ns/dcat#>
PREFIX dct: <http://purl.org/dc/terms/>
PREFIX MBD: <https://ns.inria.fr/metaboKG/data/>
PREFIX MBS: <https://ns.inria.fr/metaboKG/schema/>
"""


COMPETENCY_QUERIES: dict[str, str] = {
    # ------------------------------------------------------------------
    # CQ6 - Molecular annotation to taxonomy
    # ------------------------------------------------------------------
    "CQ6": """
SELECT ?taxon ?ik (COUNT(DISTINCT ?coll) AS ?nStudies)
WHERE {
  ?ann  a MBS:MolecularAnnotation ; 
        SIO:000675 ?uA ; 
        SIO:000008 ?lib .

  ?lib  a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn  a MS:1002894 ; prov:value ?ik .

  ?uA   MBS:collectionID ?coll .
  
  ?samp a SIO:001050 ; SIO:000675 ?uS ; prov:wasDerivedFrom ?src .
  ?uS   MBS:collectionID ?coll .
  ?src  a ?taxon .
  FILTER STRSTARTS(STR(?taxon), "http://purl.obolibrary.org/obo/NCBITaxon_")
}
GROUP BY ?taxon ?ik
HAVING (COUNT(DISTINCT ?coll) > 2)
ORDER BY DESC(?nStudies)
LIMIT 10
""",
    # ------------------------------------------------------------------
    # CQ7 - Sample preperation and MS instrument for each molecule
    # ------------------------------------------------------------------
    "CQ7": """
SELECT ?extractionMethod ?msInstrument ?ik (COUNT(DISTINCT ?ik) AS ?nIk)
WHERE {
  ?prot a SIO:001043 ; SIO:000675 ?uS ; SIO:000008 ?extractionMethod, ?msInstrument .
  ?extractionMethod a CHEBI:46787 .
  ?msInstrument a MS:1000463 .

  ?uS MBS:collectionID ?coll .

  ?ann a MBS:MolecularAnnotation ; SIO:000675 ?uA ; SIO:000008 ?lib .
  ?uA MBS:collectionID ?coll .
  ?lib  a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn  a MS:1002894 ; prov:value ?ik .
}
GROUP BY ?extractionMethod ?msInstrument ?ik
ORDER BY DESC(?nIk)
LIMIT 10
""",
    # ------------------------------------------------------------------
    # CQ2 - Process and workflow traceability
    # ------------------------------------------------------------------
    "CQ2": """
SELECT ?ann ?cluster ?tool ?feature ?title ?mzmlFile ?software
WHERE {
  # -- annotation side: annotation → cluster/consensus → feature → mzML
  ?ann a MBS:MolecularAnnotation ;
       SIO:000675 ?uaiAnn ;
       prov:wasDerivedFrom ?cluster .
       prov:wasGeneratedBy ?tool .
  ?cluster prov:wasDerivedFrom ?feature .
  prov:wasAssociatedWith ?software.

  ?uaiAnn MBS:collectionID ?collection .
          MBS:mzml ?mzmlFile .
  ?collection dct:title ?title .
}
LIMIT 10
""",
#     # ------------------------------------------------------------------
#     # CQ4 - Compound x library coverage
#     # ------------------------------------------------------------------
#     "CQ4": """
# SELECT ?ik (COUNT(DISTINCT ?lib) AS ?nLibraries)
# WHERE {
#   ?lib a MS:1003172 ; SIO:000008 ?ikn .
#   ?ikn a MS:1002894 ; prov:value ?ik .
# }
# GROUP BY ?ik
# ORDER BY DESC(?nLibraries)
# """,
}


# ---------------------------------------------------------------------------
# SPARQL helpers
# ---------------------------------------------------------------------------

def run_query(endpoint: str, sparql: str, timeout: float) -> tuple[str, float, dict, str]:
    """POST a SPARQL query; return (status, elapsed_seconds, n_rows, detail).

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
        # rows = len(data.get("results", {}).get("bindings", []))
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
        help="Run only these CQ ids (e.g. --only CQ1 CQ3 CQ27).",
    )
    parser.add_argument(
            "--timeout", type=float, default=180.0,
            help="Per-query timeout in seconds",
    )
    args = parser.parse_args()

    endpoint = args.endpoint
    print(f"[info] SPARQL endpoint: {endpoint}")

    queries = COMPETENCY_QUERIES
    if args.only:
        wanted = set(args.only)
        queries = {k: v for k, v in queries.items() if k in wanted}
        missing = wanted - set(queries)
        if missing:
            print(f"[warn] Unknown CQ ids ignored: {sorted(missing)}", file=sys.stderr)

    print(f"\n[info] Running {len(queries)} competency queries (output dir: {CQ_OUTPUT_DIR}) ...")
    CQ_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    for name, sparql in queries.items():
        if (CQ_OUTPUT_DIR / f"{name}.csv").exists():
            print(f"\n[{name}] SKIPPED (output file already exists)")
            continue

        full_query = SPARQL_PREFIXES + "\n" + sparql
        status, elapsed, res, detail = run_query(endpoint, full_query, args.timeout)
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
