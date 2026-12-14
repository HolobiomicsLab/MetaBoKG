"""Compute FAIR-Checker-style and accountability scores for MetaBoKG.

The method follows `evaluation/MetaBoKG_evaluation.md` (WP4 and WP6):

* FAIR: the 12 FAIR-Checker metrics, each scored 0/1/2 (total /24), applied
  to every ``dcat:Dataset`` and ``dcat:Catalog`` description in the graph.
  Resolution and online OLS lookups are replaced by the "static OLS
  allowlist" assumption documented in the evaluation file: every non-local
  vocabulary URI is treated as OLS-known and local ``MBS:`` terms are kept
  out of the shared-vocabulary test.
* Accountability: LiQuID dimensions who / when / where / how / what, as
  coverage (a dataset counts for a dimension when at least one triple of
  that dimension is present).

The script only reads the graph; it writes a per-resource CSV and a summary
Markdown file under ``evaluation/``.

Usage::

    python evaluation/fair_accountability.py \
        --endpoint http://localhost:8890/sparql \
        --outdir evaluation/fair_results
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import requests

MAIN_GRAPH = "https://ns.inria.fr/metaboKG/graph/main"
LOCAL_NS = "https://ns.inria.fr/metaboKG/"

RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
DCT = "http://purl.org/dc/terms/"
DCAT = "http://www.w3.org/ns/dcat#"
PROV = "http://www.w3.org/ns/prov#"
FOAF = "http://xmlns.com/foaf/0.1/"
SCHEMA = "http://schema.org/"

TYPE = RDF + "type"
DATASET = DCAT + "Dataset"
CATALOG = DCAT + "Catalog"

#: Description predicates fetched for every dataset/catalog. ``prov:hadMember``
#: is deliberately left out: it links a job to tens of thousands of spectra.
DESCRIPTION_PREDICATES = [
    DCT + "identifier", DCT + "title", DCT + "description", DCT + "license",
    DCT + "rights", DCT + "accessRights", DCT + "creator", DCT + "publisher",
    DCT + "created", DCT + "issued", DCT + "modified", DCT + "source",
    DCT + "conformsTo", DCT + "isReferencedBy",
    DCAT + "landingPage", DCAT + "downloadURL", DCAT + "accessURL",
    DCAT + "distribution", DCAT + "dataset",
    FOAF + "homepage", FOAF + "maker",
    PROV + "wasGeneratedBy", PROV + "wasDerivedFrom", PROV + "used",
    PROV + "generatedAtTime", PROV + "wasAttributedTo",
    SCHEMA + "author", SCHEMA + "creator", SCHEMA + "dateCreated",
]

#: Namespaces treated as "shared, OLS-known" vocabularies.
KNOWN_NAMESPACES = (
    "http://purl.org/dc/terms/",
    "http://www.w3.org/ns/dcat#",
    "http://www.w3.org/ns/prov#",
    "http://xmlns.com/foaf/0.1/",
    "http://www.w3.org/2000/01/rdf-schema#",
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "http://www.w3.org/2004/02/skos/core#",
    "http://www.w3.org/2001/XMLSchema#",
    "http://www.w3.org/2002/07/owl#",
    "http://schema.org/",
    "http://semanticscience.org/resource/",
    "http://purl.obolibrary.org/obo/",
    "http://purl.allotrope.org/",
    "https://w3id.org/emi#",
)

WHO_PREDS = [DCT + "creator", DCT + "publisher", FOAF + "maker",
             SCHEMA + "author", SCHEMA + "creator", PROV + "wasAttributedTo"]
WHEN_PREDS = [DCT + "created", DCT + "issued", DCT + "modified",
              PROV + "generatedAtTime", SCHEMA + "dateCreated"]
WHERE_PREDS = [DCAT + "landingPage", DCAT + "downloadURL", DCAT + "accessURL",
               FOAF + "homepage", DCT + "source"]
HOW_PREDS = [PROV + "wasGeneratedBy", PROV + "used", DCT + "conformsTo"]
WHAT_PREDS = [DCT + "identifier", DCT + "title", DCT + "description"]

FAIR_METRICS = ["F1A", "F1B", "F2A", "F2B", "A1.1", "A1.2",
                "I1", "I2", "I3", "R1.1", "R1.2", "R1.3"]


def query(endpoint: str, graph: str, sparql: str, timeout: float) -> list[dict]:
    """Run a SPARQL query and return its rows as dicts."""
    resp = requests.get(
        endpoint,
        params={"query": sparql, "format": "application/sparql-results+json"},
        headers={"Accept": "application/sparql-results+json"},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()["results"]["bindings"]


def fetch_types(endpoint: str, graph: str, timeout: float) -> dict[str, set[str]]:
    sparql = f"""
    SELECT DISTINCT ?s ?t WHERE {{
      GRAPH <{graph}> {{
        {{ ?s a <{DATASET}> . BIND(<{DATASET}> AS ?t) }}
        UNION
        {{ ?s a <{CATALOG}> . BIND(<{CATALOG}> AS ?t) }}
      }}
    }}
    """
    types: dict[str, set[str]] = defaultdict(set)
    for row in query(endpoint, graph, sparql, timeout):
        types[row["s"]["value"]].add(row["t"]["value"])
    return types


def fetch_description(endpoint: str, graph: str, timeout: float) -> dict[str, dict[str, list[tuple[str, str]]]]:
    """Outgoing description triples of every dataset/catalog, by predicate.

    Each object is ``(term_type, value)`` where term_type is "uri" or
    "literal". Bound type patterns keep this off the slow path of a
    variable-predicate ``FILTER``.
    """
    values = " ".join(f"<{p}>" for p in DESCRIPTION_PREDICATES)
    sparql = f"""
    SELECT ?s ?p ?o WHERE {{
      GRAPH <{graph}> {{
        {{ ?s a <{DATASET}> }} UNION {{ ?s a <{CATALOG}> }}
        VALUES ?p {{ {values} }}
        ?s ?p ?o .
      }}
    }}
    """
    props: dict[str, dict[str, list[tuple[str, str]]]] = defaultdict(lambda: defaultdict(list))
    for row in query(endpoint, graph, sparql, timeout):
        props[row["s"]["value"]][row["p"]["value"]].append(
            (row["o"]["type"], row["o"]["value"])
        )
    return props


def iri_values(preds, predicate: str) -> list[str]:
    return [v for t, v in preds.get(predicate, []) if t == "uri"]


def literal_values(preds, predicate: str) -> list[str]:
    return [v for t, v in preds.get(predicate, []) if t == "literal"]


def any_value(preds, predicates) -> bool:
    return any(preds.get(p) for p in predicates)


def urls(preds) -> list[str]:
    out = []
    for items in preds.values():
        for t, v in items:
            if t == "uri" and v.startswith(("http://", "https://")):
                out.append(v)
    return out


def authorities(url_list: list[str]) -> set[str]:
    return {
        u.split("://", 1)[1].split("/", 1)[0].lower()
        for u in url_list
        if "://" in u
    }


def namespace(iri: str) -> str:
    for sep in ("#", "/"):
        if sep in iri:
            return iri.rsplit(sep, 1)[0] + sep
    return iri


def vocabularies(preds, types: set[str]):
    """Return (known, unknown) counts of non-local vocabulary namespaces used.

    Only classes (rdf:type objects) and predicates are vocabulary terms;
    object IRIs (landing pages, licences, ...) are instances, not terms.
    """
    iris = set(types)
    iris.update(p for p, items in preds.items() if items)
    known = unknown = 0
    for iri in iris:
        if iri.startswith(LOCAL_NS) or iri.startswith("_:"):
            continue
        ns = namespace(iri)
        if any(ns.startswith(k) for k in KNOWN_NAMESPACES):
            known += 1
        else:
            unknown += 1
    return known, unknown


def score_fair(preds, types: set[str]) -> dict[str, int]:
    """Score the 12 FAIR-Checker metrics (0/1/2) for one resource."""
    landing = iri_values(preds, DCAT + "landingPage")
    access = iri_values(preds, DCAT + "accessURL") + iri_values(preds, DCAT + "downloadURL")
    homepage = iri_values(preds, FOAF + "homepage")
    identifiers = literal_values(preds, DCT + "identifier") + iri_values(preds, DCT + "identifier")
    resource_urls = [
        u for u in landing + access + homepage
        if u.startswith(("http://", "https://"))
    ]
    id_urls = [u for u in identifiers if u.startswith(("http://", "https://"))]

    has_license = bool(preds.get(DCT + "license"))
    has_rights = bool(preds.get(DCT + "rights"))
    has_access = bool(preds.get(DCT + "accessRights"))
    has_policy = has_license or has_rights or has_access

    described_preds = [p for p, items in preds.items() if items]
    n_metadata = len(described_preds)
    has_description = bool(
        preds.get(DCT + "title") or preds.get(DCT + "description")
        or preds.get(RDF + "type")
    )

    known, unknown = vocabularies(preds, types)
    vocab_total = known + unknown
    vocab_ratio = known / vocab_total if vocab_total else 0.0

    n_auth = len(authorities(urls(preds)))

    s: dict[str, int] = {}
    # F1A: unique, resolvable identifier
    s["F1A"] = 2 if resource_urls or id_urls else (1 if identifiers else 0)
    # F1B: persistent identifier
    s["F1B"] = 2 if identifiers else (1 if resource_urls else 0)
    # F2A: structured metadata + access policy
    s["F2A"] = 2 if n_metadata >= 3 and has_policy else (1 if n_metadata or has_policy else 0)
    # F2B: shared vocabularies
    s["F2B"] = 2 if vocab_ratio >= 0.99 else (1 if vocab_ratio >= 0.5 else 0)
    # A1.1: open protocol (HTTP resolution)
    s["A1.1"] = 2 if resource_urls else 0
    # A1.2: access rights
    s["A1.2"] = 2 if has_access else (1 if (has_license or has_rights) else 0)
    # I1: machine-readable (the graph is RDF by construction)
    s["I1"] = 2
    # I2: shared ontologies
    s["I2"] = s["F2B"]
    # I3: external links
    s["I3"] = 2 if n_auth >= 3 else (1 if n_auth else 0)
    # R1.1: licence
    s["R1.1"] = 2 if has_license else (1 if has_rights else 0)
    # R1.2: provenance (a publication reference is partial provenance)
    prov_dims = [PROV + "wasGeneratedBy", PROV + "wasDerivedFrom", PROV + "used",
                 PROV + "generatedAtTime", DCT + "source"]
    s["R1.2"] = 2 if any_value(preds, prov_dims) else (
        1 if (preds.get(DCT + "isReferencedBy") or preds.get(DCT + "creator")
              or preds.get(DCT + "publisher")) else 0
    )
    # R1.3: community standards
    s["R1.3"] = s["F2B"]
    return s


def fetch_paper_creators(endpoint: str, graph: str, timeout: float) -> set[str]:
    """IRIs of the papers that carry a ``dct:creator`` (authors)."""
    sparql = f"""
    SELECT DISTINCT ?p WHERE {{
      GRAPH <{graph}> {{ ?p <{DCT}creator> ?c }}
    }}
    """
    return {row["p"]["value"] for row in query(endpoint, graph, sparql, timeout)}


def accountability(preds, paper_creators: set[str] = frozenset()) -> dict[str, bool]:
    """LiQuID dimensions for one resource.

    A dataset has no creator of its own: ``who`` is inherited from the paper
    it cites (``dct:isReferencedBy``) when that paper has a ``dct:creator``.
    """
    referenced = set(iri_values(preds, DCT + "isReferencedBy"))
    return {
        "who": any_value(preds, WHO_PREDS) or bool(referenced & paper_creators),
        "when": any_value(preds, WHEN_PREDS),
        "where": any_value(preds, WHERE_PREDS),
        "how": any_value(preds, HOW_PREDS),
        "what": any_value(preds, WHAT_PREDS),
    }


def resource_kind(types: set[str]) -> str:
    if CATALOG in types:
        return "Catalog"
    return "Dataset"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--endpoint", default="http://localhost:8890/sparql")
    parser.add_argument("--graph", default=MAIN_GRAPH)
    parser.add_argument("--outdir", default="evaluation/fair_results")
    parser.add_argument("--timeout", type=float, default=1800.0)
    parser.add_argument("--limit", type=int, default=0,
                        help="Limit the number of resources (0 = all).")
    args = parser.parse_args()

    print(f"[info] endpoint {args.endpoint}")
    print(f"[info] graph    {args.graph}")
    types = fetch_types(args.endpoint, args.graph, args.timeout)
    print(f"[info] {len(types)} dataset/catalog nodes typed in the graph")

    props = fetch_description(args.endpoint, args.graph, args.timeout)
    print(f"[info] description triples fetched for {len(props)} nodes")

    paper_creators = fetch_paper_creators(args.endpoint, args.graph, args.timeout)
    print(f"[info] {len(paper_creators)} papers with a dct:creator")

    iri_list = sorted(set(types) | set(props))
    if args.limit:
        iri_list = iri_list[: args.limit]

    # catalog -> datasets, for the per-catalog roll-up
    membership: dict[str, str] = {}
    for iri in iri_list:
        for ds in iri_values(props.get(iri, {}), DCAT + "dataset"):
            membership.setdefault(ds, iri)

    rows = []
    for iri in iri_list:
        preds = props.get(iri, {})
        rtypes = types.get(iri, set())
        fair = score_fair(preds, rtypes)
        acc = accountability(preds, paper_creators)
        kind = resource_kind(rtypes)
        rows.append({
            "iri": iri,
            "kind": kind,
            "catalog": membership.get(iri, ""),
            "fair_total": sum(fair.values()),
            **{f"fair_{k}": v for k, v in fair.items()},
            **{f"acc_{k}": int(v) for k, v in acc.items()},
        })

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0].keys()) if rows else ["iri", "kind", "catalog", "fair_total"]
    with open(outdir / "fair_accountability.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    # aggregates
    def mean(values):
        return sum(values) / len(values) if values else 0.0

    by_kind: dict[str, list[dict]] = defaultdict(list)
    by_catalog: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_kind[row["kind"]].append(row)
        if row["catalog"]:
            by_catalog[row["catalog"]].append(row)

    lines = ["# FAIR and accountability results", "",
             f"Generated {datetime.now().isoformat(timespec='seconds')} from `{args.graph}`.",
             "Method: `evaluation/MetaBoKG_evaluation.md` WP4/WP6.", "",
             "FAIR metrics are scored 0/1/2 (total /24).", ""]

    lines += ["## FAIR by resource kind", "",
              "| Kind | n | mean total /24 | " +
              " | ".join(FAIR_METRICS) + " |",
              "|---|---:|---:|" + "---:|" * len(FAIR_METRICS)]
    for kind, items in sorted(by_kind.items()):
        metric_means = [mean([r[f"fair_{m}"] for r in items]) for m in FAIR_METRICS]
        lines.append(
            f"| {kind} | {len(items)} | {mean([r['fair_total'] for r in items]):.2f} | "
            + " | ".join(f"{x:.2f}" for x in metric_means) + " |"
        )

    lines += ["", "## FAIR by catalog", "",
              "| Catalog | n | mean total /24 | F1A | F1B | F2A | A1.2 | R1.1 | R1.2 |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for cat, items in sorted(by_catalog.items()):
        lines.append(
            f"| {cat.split('/')[-1]} | {len(items)} | "
            f"{mean([r['fair_total'] for r in items]):.2f} | "
            f"{mean([r['fair_F1A'] for r in items]):.2f} | "
            f"{mean([r['fair_F1B'] for r in items]):.2f} | "
            f"{mean([r['fair_F2A'] for r in items]):.2f} | "
            f"{mean([r['fair_A1.2'] for r in items]):.2f} | "
            f"{mean([r['fair_R1.1'] for r in items]):.2f} | "
            f"{mean([r['fair_R1.2'] for r in items]):.2f} |"
        )

    lines += ["", "## Accountability coverage (LiQuID)", "",
              "Fraction of resources with at least one triple for the dimension.", "",
              "| Kind | n | who | when | where | how | what |",
              "|---|---:|---:|---:|---:|---:|---:|"]
    for kind, items in sorted(by_kind.items()):
        cells = [mean([r[f"acc_{d}"] for r in items]) for d in ("who", "when", "where", "how", "what")]
        lines.append(f"| {kind} | {len(items)} | " + " | ".join(f"{x:.2%}" for x in cells) + " |")

    lines += ["", "## Accountability gaps", ""]
    for dim in ("who", "when", "where", "how", "what"):
        missing = sum(1 for r in rows if not r[f"acc_{dim}"])
        lines.append(f"- **{dim}**: missing on {missing}/{len(rows)} resources.")

    (outdir / "fair_accountability_summary.md").write_text("\n".join(lines) + "\n",
                                                           encoding="utf-8")
    print(f"[done] {len(rows)} resources -> {outdir}/fair_accountability.csv")
    print(f"[done] summary -> {outdir}/fair_accountability_summary.md")
    print("\n".join(lines[:40]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
