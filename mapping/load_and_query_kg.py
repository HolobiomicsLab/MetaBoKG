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

CQ_OUTPUT_DIR = Path("CQ")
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
    # CQ1 - Bridge integrity: GNPS annotations on PanRedu samples
    # ------------------------------------------------------------------
    "CQ1": """
SELECT ?title (COUNT(DISTINCT ?ann) AS ?nAnn) (COUNT(DISTINCT ?samp) AS ?nSamp)
       (SAMPLE(?taxon) AS ?taxonExample)
WHERE {
  ?ann  a MBS:MolecularAnnotation ; SIO:000675 ?uA . ?uA MBS:collectionID ?coll .
  ?samp a SIO:001050 ;                  SIO:000675 ?uS . ?uS MBS:collectionID ?coll .
  ?coll dct:title ?title .
  OPTIONAL {
    ?samp prov:wasDerivedFrom ?src . ?src a ?taxon .
    FILTER STRSTARTS(STR(?taxon), "http://purl.obolibrary.org/obo/NCBITaxon_")
  }
}
GROUP BY ?title
ORDER BY DESC(?nAnn)
""",
    # ------------------------------------------------------------------
    # CQ2 - Score-confidence stratification
    # ------------------------------------------------------------------
    "CQ2": """
SELECT ?title
       (AVG(xsd:decimal(?mq))  AS ?avgMQ)
       (AVG(xsd:decimal(?sp))  AS ?avgSharedPeaks)
       (COUNT(?ann) AS ?n)
WHERE {
  ?ann a MBS:MolecularAnnotation ;
       SIO:000675 ?u ; prov:hasPrimarySource ?ir .
  ?ir a MS:1001405 ;
      prov:had_member ?mqNode , ?spNode .
  ?mqNode a MBS:MQScore ; prov:value ?mq .
  ?spNode a MS:1003306    ; prov:value ?sp .
  ?u MBS:collectionID ?coll . ?coll dct:title ?title .
}
GROUP BY ?title
ORDER BY DESC(?avgMQ)
""",
    # ------------------------------------------------------------------
    # CQ3 - Classyfire x NPC co-classification
    # ------------------------------------------------------------------
    "CQ3": """
SELECT ?cfClassLabel ?npcPathwayLabel (COUNT(DISTINCT ?ann) AS ?n)
WHERE {
  ?ann a MBS:MolecularAnnotation ;
       SIO:000008 ?cca , ?ncn .
  ?cca SIO:000223 MBS:CF_Class ; prov:value ?cfClassLabel .
  ?ncn SIO:000223 NPC:Pathway       ; prov:value ?npcPathwayLabel .
}
GROUP BY ?cfClassLabel ?npcPathwayLabel
ORDER BY DESC(?n)
""",
    # ------------------------------------------------------------------
    # CQ4 - Compound x library coverage
    # ------------------------------------------------------------------
    "CQ4": """
SELECT ?ik (COUNT(DISTINCT ?lib) AS ?nLibraries)
WHERE {
  ?lib a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn a MS:1002894 ; prov:value ?ik .
}
GROUP BY ?ik
ORDER BY DESC(?nLibraries)
""",
}


# ---------------------------------------------------------------------------
# SPARQL helpers
# ---------------------------------------------------------------------------

def run_query(endpoint: str, sparql: str) -> dict:
    r = requests.post(
        endpoint,
        data={"query": sparql},
        headers={"Accept": "application/sparql-results+json"},
        timeout=600,
    )
    r.raise_for_status()
    return r.json()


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
    for name, sparql in queries.items():
        if (CQ_OUTPUT_DIR / f"{name}.csv").exists():
            print(f"\n[{name}] SKIPPED (output file already exists)")
            continue
        try:
            t0 = time.time()
            res = run_query(endpoint, SPARQL_PREFIXES + "\n" + sparql)
            dt = time.time() - t0
            out_path = save_results_csv(name, res, CQ_OUTPUT_DIR)
            n_rows = len(res.get("results", {}).get("bindings", []))
            print(f"\n[{name}] executed in {dt:.2f}s -> {out_path} ({n_rows} rows)")
            print_results(name, res)
        except Exception as e:  # noqa: BLE001
            print(f"\n[{name}] FAILED: {e}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    sys.exit(main())
