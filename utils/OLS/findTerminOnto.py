"""
findTerminOnto.py
-----------------
Match terms from a CSV file against ontology databases using the EBI OLS4 API
(https://www.ebi.ac.uk/ols4).

Up to *top* candidate URIs are returned for each term, each stored in its own
column (uri_1, uri_2, …, uri_<top>), with a matching label column beside each
URI column (label_1, label_2, …, label_<top>).  Unmatched positions get "null".

Preprocessing (applied to every sub-term before querying)
----------------------------------------------------------
- Cells may contain multiple terms separated by ";": each sub-term is queried
  individually and results are joined back with ";".
- Concentration/ratio suffixes such as "(1:1)", "(2:1:0.5)" are automatically
  stripped so that "dichloromethane-methanol (1:1)" is looked up as
  "dichloromethane-methanol".
- Comma-separated mixture terms such as "chloroform,methanol,water" are split
  on "," and each component is queried individually; results are joined with
  ";".  This splitting occurs after concentration stripping, so
  "acetonitrile,water (80:20, v/v)" is first reduced to "acetonitrile,water"
  and then split into ["acetonitrile", "water"].

Usage
-----
python utils/OLS/findTerminOnto.py \\
    --terms    data/terms.csv \\
    --column   term \\
    --output   output/matched_terms.csv \\
    --ontology chebi,ms \\
    --top      5

Common options
--------------
--column     Column name in the input CSV    (default: term)
--output     Output CSV path                 (default: matched_terms.csv)
--delay      Seconds between API calls       (default: 0.1)

OLS4 options
------------
--ontology   Comma-sep ontology IDs, e.g. chebi,ms,efo
--type       Entity type: class | property | individual | ontology (default: class)
--no-exact   Disable exact matching (broader results)
--top        Number of top URIs to return per term, one column each (default: 1)
"""

import argparse
import csv
import os
import re
import sys
import time
from typing import Optional

import pandas as pd
import requests

# ---------------------------------------------------------------------------
# API base URL
# ---------------------------------------------------------------------------
OLS_SEARCH_URL = "https://www.ebi.ac.uk/ols4/api/search"

OLS_DEFAULT_FIELDS = [
    "iri", "label", "short_form", "obo_id",
    "ontology_name", "ontology_prefix", "description", "type",
    "exact_synonyms", "related_synonyms",
]


# ---------------------------------------------------------------------------
# Term pre-processing
# ---------------------------------------------------------------------------

# Matches ratio/concentration patterns like "(1:1)", "(2:1:0.5)", "(80:20, v/v)"
_CONCENTRATION_RE = re.compile(
    r"\s*\(.+\)",
    re.IGNORECASE,
)


def _strip_concentration(term: str) -> str:
    """
    Remove concentration/ratio suffixes from a term string.

    Examples
    --------
    "dichloromethane-methanol (1:1)"   → "dichloromethane-methanol"
    "acetonitrile-water (80:20, v/v)"  → "acetonitrile-water"
    "ethyl acetate (1:2:0.5)"          → "ethyl acetate"
    "methanol"                         → "methanol"  (unchanged)
    """
    cleaned = _CONCENTRATION_RE.sub("", term).strip()
    return cleaned if cleaned else term


# ---------------------------------------------------------------------------
# EBI OLS4 backend
# ---------------------------------------------------------------------------

def _search_ols(
    term: str,
    *,
    ontologies: Optional[list[str]],
    entity_type: str,
    exact: bool,
    top: int,
    session: requests.Session,
) -> list[tuple[str, str]]:
    """
    Query the EBI OLS4 /api/search endpoint.

    Returns a list of up to *top* (uri, label) pairs where *uri* is the
    obo_id (preferred) or full IRI and *label* is the ontology term label.
    An empty list is returned when no results are found or on error.
    """
    params: dict = {
        "q":         term,
        "exact":     str(exact).lower(),
        "rows":      top,
        "fieldList": ",".join(OLS_DEFAULT_FIELDS),
        "format":    "json",
    }
    if ontologies:
        params["ontology"] = ",".join(ontologies)
    if entity_type:
        params["type"] = entity_type

    try:
        resp = session.get(OLS_SEARCH_URL, params=params, timeout=15)
        resp.raise_for_status()
    except requests.exceptions.RequestException as exc:
        print(f"  [warn] OLS HTTP error for '{term}': {exc}", file=sys.stderr)
        return []

    docs = resp.json().get("response", {}).get("docs", [])
    pairs: list[tuple[str, str]] = []
    for doc in docs[:top]:
        uri = doc.get("obo_id") or doc.get("iri")
        if uri:
            label = doc.get("label") or ""
            pairs.append((uri, label))
    return pairs


# ---------------------------------------------------------------------------
# Main processing function
# ---------------------------------------------------------------------------

separator = ';'
comma_skip = True
def process(
    terms_csv: str,
    term_column: str,
    output_csv: str,
    *,
    delay: float = 0.1,
    ontologies: Optional[list[str]] = None,
    entity_type: str = "class",
    exact: bool = True,
    top: int = 1,
) -> pd.DataFrame:
    """
    Read terms from *terms_csv*, query EBI OLS4 for each one, and write
    results to *output_csv*.

    Output columns: term, uri_1, label_1, uri_2, label_2, …, uri_<top>, label_<top>
    Each uri_N column holds the N-th best URI for that term (or "null").
    Each label_N column holds the ontology label for that URI (or "null").
    When a cell contains several sub-terms (";"-separated or comma-split
    mixture components) the URIs and labels for each position are joined with ";".
    """
    # -- Read terms ----------------------------------------------------------
    terms_df = pd.read_csv(terms_csv) # skiprows=1
    if term_column not in terms_df.columns:
        available = ", ".join(terms_df.columns.tolist())
        sys.exit(
            f"[error] Column '{term_column}' not found in '{terms_csv}'.\n"
            f"        Available columns: {available}"
        )

    raw_cells: list[str] = terms_df[term_column].dropna().astype(str).tolist()

    expanded: list[tuple[str, list[list[str]]]] = []
    for cell in raw_cells:
        semi_terms = [t.strip() for t in cell.split(separator) if t.strip()]
        groups: list[list[str]] = []
        for st in semi_terms:
            qt = _strip_concentration(st)
            if "," in qt and not comma_skip:
                components = [c.strip() for c in qt.split(",") if c.strip()]
                groups.append(components)
            else:
                groups.append([qt])
        expanded.append((cell, groups))

    total_lookups = sum(len(comp) for _, groups in expanded for comp in groups)
    print(f"[info] {len(raw_cells)} cells → {total_lookups} individual terms to look up via EBI OLS4.")
    print(f"[info] Returning top {top} URI(s) per term.")
    if ontologies:
        print(f"[info] Restricted to ontologies: {', '.join(ontologies)}")

    # -- Query ---------------------------------------------------------------
    # rows_out[i] is a dict: {"term": ..., "uri_1": ..., "uri_2": ..., ...}
    rows_out: list[dict] = []
    matched_any = 0
    lookup_index = 0

    uri_columns   = [f"uri_{n}"   for n in range(1, top + 1)]
    label_columns = [f"label_{n}" for n in range(1, top + 1)]

    with requests.Session() as session:
        session.headers.update({"Accept": "application/json"})

        for cell, groups in expanded:
            cell_uris:   list[list[str]] = [[] for _ in range(top)]
            cell_labels: list[list[str]] = [[] for _ in range(top)]

            for components in groups:
                original_semi = ",".join(components)
                if len(components) > 1:
                    print(f"         ↳ comma mixture split: {original_semi!r} → {components}")

                comp_pos_uris:   list[list[str]] = [[] for _ in range(top)]
                comp_pos_labels: list[list[str]] = [[] for _ in range(top)]

                for component in components:
                    lookup_index += 1

                    pairs = _search_ols(
                        component,
                        ontologies=ontologies,
                        entity_type=entity_type,
                        exact=exact,
                        top=top,
                        session=session,
                    )

                    if pairs:
                        matched_any += 1

                    for k in range(top):
                        if k < len(pairs):
                            uri, label = pairs[k]
                            comp_pos_uris[k].append(uri)
                            comp_pos_labels[k].append(label)
                        else:
                            comp_pos_uris[k].append("null")
                            comp_pos_labels[k].append("null")

                    summary = " | ".join(uri for uri, _ in pairs) if pairs else "— not found"
                    print(f"  [{lookup_index:>4}/{total_lookups}] {component!r:45s}  →  {summary}")

                    if delay > 0 and lookup_index < total_lookups:
                        time.sleep(delay)

                for k in range(top):
                    cell_uris[k].append(";".join(comp_pos_uris[k]))
                    cell_labels[k].append(";".join(comp_pos_labels[k]))

            row: dict = {"term": cell}
            for k, (uri_col, label_col) in enumerate(zip(uri_columns, label_columns)):
                row[uri_col]   = separator.join(cell_uris[k])
                row[label_col] = separator.join(cell_labels[k])
            rows_out.append(row)

    # -- Save ----------------------------------------------------------------
    out_columns = ["term"]
    for uri_col, label_col in zip(uri_columns, label_columns):
        out_columns += [uri_col, label_col]
    result_df = pd.DataFrame(rows_out, columns=out_columns)
    os.makedirs(os.path.dirname(os.path.abspath(output_csv)), exist_ok=True)
    result_df.to_csv(output_csv, index=False, quoting=csv.QUOTE_NONNUMERIC)

    print(f"\n[info] Results saved to '{output_csv}'.")
    print(f"[info] Matched (at least one URI) {matched_any}/{total_lookups} term lookups.")
    return result_df


# ---------------------------------------------------------------------------
# CLI entry-point
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=(
            "Match terms from a CSV against EBI OLS4 ontologies and export a CSV "
            "with prefixed URIs (one column per candidate URI rank)."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    p.add_argument("--terms",   required=True,
                   help="Path to the CSV file containing the terms to search.")
    p.add_argument("--column",  default="term",
                   help="Name of the column in the CSV that holds the term strings.")
    p.add_argument("--output",  default="matched_terms.csv",
                   help="Destination path for the output CSV.")
    p.add_argument("--delay",   type=float, default=0.1,
                   help="Seconds to wait between successive API calls.")

    ols = p.add_argument_group("OLS4 options")
    ols.add_argument("--ontology",  default=None,
                     help="Comma-separated ontology IDs (e.g. chebi,ms,efo).")
    ols.add_argument("--type",      default="class", dest="entity_type",
                     help="Entity type: class | property | individual | ontology.")
    ols.add_argument("--no-exact",  action="store_true", dest="no_exact",
                     help="Disable exact matching (returns broader results).")
    ols.add_argument("--top",       type=int, default=1,
                     help="Number of top URIs to retrieve per term (one output column each).")

    return p


if __name__ == "__main__":
    args = _build_parser().parse_args()

    ontologies = (
        [o.strip() for o in args.ontology.split(",") if o.strip()]
        if args.ontology
        else None
    )

    process(
        terms_csv=args.terms,
        term_column=args.column,
        output_csv=args.output,
        delay=args.delay,
        ontologies=ontologies,
        entity_type=args.entity_type,
        exact=not args.no_exact,
        top=args.top,
    )
