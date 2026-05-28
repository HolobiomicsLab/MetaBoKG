"""CSVW (CSV on the Web) normalization + validation for the CSV logical sources
of the RML mappings.

Role of CSVW here — Option A (decided 2026-05-28, see
IMPROVEMENTS_FROM_ASB_ANALYSIS.md §2.1.1):

  - CSVW does *header normalization*. Each variant CSV's column ``titles`` map
    to a stable canonical ``name``; ``normalize()`` materializes a canonical CSV
    whose headers are those names, so a single per-method RML+FnO mapping can
    consume every variant without seeing the column-title drift.
  - CSVW also gives *datatype / required-column validation* as a QC side benefit
    (``validate()``) — useful for metabolomics tables.
  - CSVW does NOT generate the RDF. The graph shape needs FnO functions
    (``func:shortuuid_uri``, ``func:pan_mapping``) and cross-table joins, neither
    of which plain CSVW can express (RFC 6570 templates are table-local and have
    no function hook; ``foreignKey`` only checks referential integrity, it does
    not drive join-based triple generation). RML+FnO therefore remains the single
    source of truth for the column->triple mapping (mapping/rml/FULL_GNPS.ttl);
    RML references the canonical ``name``s emitted here.

Per annotation method — the same standardization for the same method:

  A GNPS job is materialized differently depending on its annotation method by
  ``mapping/script.py::gnps_to_dfs`` (FBMN vs MN), and ``FULL_GNPS.ttl`` is
  ``GNPS.ttl`` + either ``FBMN_GNPS.ttl`` or ``MN_GPNS.ttl``. Each method emits
  its own set of canonical CSVs in ``mapping/tmp/``. We describe one CSVW table
  per canonical CSV and group them by method (``GNPS_METHODS``) so the *same*
  canonical schema is applied to every variant of the *same* method — the CSVW
  equivalent of the per-method renaming/standardization ``gnps_to_dfs`` does:

    shared (both methods): gnps_data, sources
    FBMN  (FBMN_GNPS.ttl): fbmn_cluster_summary, fbmn_abundance
    MN    (MN_GPNS.ttl)  : cluster_summary, cluster_info

  Canonical ``name``s are exactly the column references in the RML, so a
  normalized CSV feeds RML unchanged.

Pipeline:

    variant CSV --normalize(titles->name)--> canonical CSV --+
    other table --normalize(titles->name)--> canonical CSV --+--> ONE RML+FnO --> RDF
                                                                  (joins + functions)

Reading/validation is delegated to the W3C-conformant ``csvw`` library
(cldf/csvw) instead of a hand-rolled CSV reader, so the descriptor is checked
against the CSVW spec and the ``titles``->``name`` + datatype casting follow the
standard algorithm.

Run:
    python mapping/csvw_schema.py                          # print the full CSVW JSON
    python mapping/csvw_schema.py --method fbmn            # only the FBMN table set
    python mapping/csvw_schema.py --method mn --out mn.json
    python mapping/csvw_schema.py --table fbmn_cluster_summary
    python mapping/csvw_schema.py --normalize canonical.csv \
        --csv mapping/tmp/fbmn_cluster_summary.csv --table fbmn_cluster_summary
    python mapping/csvw_schema.py --validate \
        --csv mapping/tmp/fbmn_cluster_summary.csv --table fbmn_cluster_summary
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import tempfile
import warnings
from pathlib import Path


# ---------------------------------------------------------------------------
# Column / table builders
# ---------------------------------------------------------------------------

def col(
    name: str,
    titles: str | None = None,
    *,
    datatype: str | None = None,
    required: bool = False,
    description: str | None = None,
) -> dict:
    """Build one CSVW column descriptor for the normalization/validation role.

    ``titles`` is the literal CSV header found in a variant; ``name`` is the
    stable canonical id the column is renamed to in the materialized CSV (and
    the id the RML mapping references). ``datatype`` and ``required`` are used by
    ``validate()``. ``dc:description`` records what the column means and, where
    relevant, which RDF node/property RML turns it into.
    """
    c: dict = {"@type": "Column", "name": name}
    if titles is not None:
        c["titles"] = titles
    if datatype is not None:
        c["datatype"] = datatype
    if required:
        c["required"] = True
    if description is not None:
        c["dc:description"] = description
    return c


def table(url: str, columns: list[dict]) -> dict:
    return {
        "@type": "Table",
        "url": url,
        "tableSchema": {"@type": "Schema", "columns": columns},
    }


# ---------------------------------------------------------------------------
# Table descriptors  (the CSV logical sources consumed by FULL_GNPS.ttl)
#
# One CSVW table per canonical CSV that mapping/script.py::gnps_to_dfs writes,
# grouped by GNPS annotation method below (see GNPS_METHODS). Canonical ``name``s
# are the column references in the RML — RML stays the single source of truth for
# column->triple mapping; here we only normalize + validate. ``dc:description``
# notes which RDF node/property RML emits.
# ---------------------------------------------------------------------------

# --- shared GNPS tables (consumed regardless of annotation method) ----------

def build_gnps_data() -> dict:
    """mapping/tmp/gnps_data.csv -> molecular annotation + result + library spectrum."""
    columns = [
        col("task_id", "task_id", datatype="string", required=True,
            description="GNPS job id; annotation/result URI component."),
        col("#Scan#", "#Scan#", datatype="integer", required=True,
            description="Consensus/cluster scan id; annotation/result URI component and join key to 'cluster index'."),
        col("NumberHits", "NumberHits", datatype="integer",
            description="Number of library hits; annotation URI component and UAI hit."),
        col("SpectrumID", "SpectrumID", datatype="string",
            description="GNPS library spectrum id; RML node MS:1003172."),
        col("MQScore", "MQScore", datatype="number",
            description="GNPS spectral-match quality score; RML node MBS:MQScore (prov:value)."),
        col("Compound_Name", "Compound_Name", datatype="string",
            description="Matched library compound name (rdfs:label on the library spectrum)."),
        col("IonMode", "IonMode", datatype="string",
            description="FNML gap: RML resolves polarity to an IRI via func:pan_mapping; "
                        "CSVW cannot do the lookup inline."),
    ]
    return table("mapping/tmp/gnps_data.csv", columns)


def build_sources() -> dict:
    """mapping/tmp/sources.csv -> UAI + collection + mzML distribution.

    One canonical schema for both methods: gnps_to_dfs renames the
    method-specific row keys (FBMN ``row ID``; MN ``#ClusterIdx`` + ``#Filename``)
    onto ``id`` / ``mzml`` before writing, so RML joins on the same columns.
    """
    columns = [
        col("id", "id", datatype="integer", required=True,
            description="Row id (FBMN row ID / MN cluster index); UAI URI component and join key."),
        col("task_id", "task_id", datatype="string", required=True,
            description="GNPS job id; UAI URI component and join key."),
        col("NumberHits", "NumberHits", datatype="integer",
            description="Number of library hits for this scan (MBS:hit in RML)."),
        col("collectionID", "collectionID", datatype="string",
            description="MassIVE dataset accession (e.g. MSV000089552); RML node dcat:Dataset / MS:1000878."),
        col("mzml", "mzml", datatype="string",
            description="mzML filename (basename); RML node dcat:Distribution / MS:1003083."),
        col("annotation_file", "annotation_file", datatype="string",
            description="Annotation-file distribution; RML emits dcat:downloadURL on its node."),
        col("feature_table", "feature_table", datatype="string",
            description="FBMN quantification-table distribution; null for MN."),
        col("download_url", "download_url", datatype="string",
            description="GNPS DownloadResult URL (dcat:downloadURL on the annotation-file node)."),
    ]
    return table("mapping/tmp/sources.csv", columns)


# --- FBMN (Feature-Based Molecular Networking) ------------------------------

def build_fbmn_cluster_summary() -> dict:
    """mapping/tmp/fbmn_cluster_summary.csv -> consensus spectrum + attributes."""
    columns = [
        col("task_id", "task_id", datatype="string", required=True,
            description="GNPS job id; join key and consensus-spectrum URI component in RML."),
        col("cluster index", "cluster index", datatype="integer", required=True,
            description="GNPS cluster index; consensus-spectrum URI component and join key."),
        col("parent mass", "parent mass", datatype="number",
            description="Selected precursor m/z; RML reifies it as an MS:1002234 node (prov:value)."),
        col("precursor charge", "precursor charge", datatype="integer",
            description="Precursor charge state; RML reifies it as an MS:1000041 node."),
        col("SumPeakIntensity", "SumPeakIntensity", datatype="number",
            description="Total ion current; RML reifies it as an MS:1000285 node."),
        col("RTMean", "RTMean", datatype="number",
            description="Mean retention time across cluster members; RML node MBS:MeanRT."),
        col("software", "software", datatype="string",
            description="FNML gap: RML resolves this to a software IRI via func:pan_mapping "
                        "(value->ontology term); CSVW cannot do the lookup inline."),
    ]
    return table("mapping/tmp/fbmn_cluster_summary.csv", columns)


def build_fbmn_abundance() -> dict:
    """mapping/tmp/fbmn_abundance.csv -> feature + per-sample abundance."""
    columns = [
        col("task_id", "task_id", datatype="string", required=True,
            description="GNPS job id; feature/abundance URI component and join key."),
        col("row ID", "row ID", datatype="integer", required=True,
            description="Feature id; feature URI component, join key to 'cluster index', RML node MBS:id."),
        col("row m/z", "row m/z", datatype="number",
            description="Feature m/z; RML reifies it as an MS:1000514 node (prov:value)."),
        col("row retention time", "row retention time", datatype="number",
            description="Feature retention time; RML reifies it as an MS:1000894 node (prov:value)."),
        col("mzml", "mzml", datatype="string",
            description="mzML filename the abundance was measured in; abundance URI component + "
                        "dcat:Distribution link (nulled when gnps_to_dfs reduces the table)."),
        col("abundance", "abundance", datatype="number",
            description="Per-sample feature abundance; RML node MBS:FeatureAbundance (prov:value) "
                        "(nulled when gnps_to_dfs reduces the table)."),
        col("software", "software", datatype="string",
            description="FNML gap: RML resolves this to a software IRI via func:pan_mapping; "
                        "CSVW cannot do the lookup inline."),
    ]
    return table("mapping/tmp/fbmn_abundance.csv", columns)


# --- MN (Molecular Networking) ----------------------------------------------

def build_mn_cluster_summary() -> dict:
    """mapping/tmp/cluster_summary.csv -> spectrum cluster + attributes."""
    columns = [
        col("task_id", "task_id", datatype="string", required=True,
            description="GNPS job id; spectrum-cluster URI component and join key."),
        col("cluster index", "cluster index", datatype="integer", required=True,
            description="GNPS cluster index; spectrum-cluster URI component and join key "
                        "(to cluster_info '#ClusterIdx' and gnps_data '#Scan#')."),
        col("parent mass", "parent mass", datatype="number",
            description="Selected precursor m/z; RML reifies it as an MS:1002234 node (prov:value)."),
        col("precursor charge", "precursor charge", datatype="integer",
            description="Precursor charge state; RML reifies it as an MS:1000041 node."),
        col("RTMean", "RTMean", datatype="number",
            description="Mean retention time across cluster members; RML node MBS:MeanRT."),
    ]
    return table("mapping/tmp/cluster_summary.csv", columns)


def build_mn_cluster_info() -> dict:
    """mapping/tmp/cluster_info.csv -> MSn member spectra of each cluster."""
    columns = [
        col("task_id", "task_id", datatype="string", required=True,
            description="GNPS job id; MSn-spectrum URI component."),
        col("#ClusterIdx", "#ClusterIdx", datatype="integer", required=True,
            description="Cluster this MSn spectrum belongs to; join key to cluster_summary 'cluster index'."),
        col("#Filename", "#Filename", datatype="string", required=True,
            description="Source mzML filename (remapped from params.xml upload_file_mapping in "
                        "gnps_to_dfs); MSn-spectrum URI component."),
        col("#SpecIdx", "#SpecIdx", datatype="integer", required=True,
            description="Spectrum index within the file; MSn-spectrum URI component."),
        col("#ParentMass", "#ParentMass", datatype="number",
            description="Precursor m/z of the MSn spectrum; RML reifies it as an MS:1002234 node."),
        col("#Charge", "#Charge", datatype="integer",
            description="Charge state of the MSn spectrum; RML reifies it as an MS:1000041 node."),
        col("#RetTime", "#RetTime", datatype="number",
            description="Retention time of the MSn spectrum; RML reifies it as an MS:1000894 node."),
    ]
    return table("mapping/tmp/cluster_info.csv", columns)


# ---------------------------------------------------------------------------
# Annotation-method table sets  (mirror mapping/script.py::gnps_to_dfs)
# ---------------------------------------------------------------------------

_SHARED_GNPS_TABLES = [build_gnps_data, build_sources]

GNPS_METHODS: dict[str, list] = {
    "fbmn": [*_SHARED_GNPS_TABLES, build_fbmn_cluster_summary, build_fbmn_abundance],
    "mn": [*_SHARED_GNPS_TABLES, build_mn_cluster_summary, build_mn_cluster_info],
}


def _tables_for(method: str | None) -> list[dict]:
    """Table descriptors for one method, or the de-duplicated union of all."""
    if method is not None:
        builders = GNPS_METHODS[method]
    else:
        builders = []
        for method_builders in GNPS_METHODS.values():
            for b in method_builders:
                if b not in builders:
                    builders.append(b)
    return [b() for b in builders]


def build_descriptor(method: str | None = None) -> dict:
    """CSVW descriptor for one GNPS annotation method, or all tables if None."""
    return {
        "@context": ["http://www.w3.org/ns/csvw", {"@language": "en"}],
        "@type": "TableGroup",
        "dc:description": (
            "CSVW column normalization (titles->canonical name) and datatype/"
            "required validation for the CSV logical sources consumed by "
            "mapping/rml/FULL_GNPS.ttl, grouped by GNPS annotation method "
            "(see GNPS_METHODS). RDF generation stays in RML+FnO."
        ),
        "tables": _tables_for(method),
    }


# ---------------------------------------------------------------------------
# Engine: delegate CSV reading / datatype handling to the csvw library
# ---------------------------------------------------------------------------

def _single_table_descriptor(table_desc: dict, csv_path: Path) -> dict:
    """A standalone CSVW descriptor whose one table points at ``csv_path``.

    The csvw library resolves ``url`` relative to the metadata file, so we keep
    the metadata file next to the CSV and reference it by basename.
    """
    tbl = {k: v for k, v in table_desc.items() if k != "url"}
    tbl["url"] = csv_path.name
    return {"@context": "http://www.w3.org/ns/csvw", "tables": [tbl]}


def _load_table(table_desc: dict, csv_path: Path):
    """Build a csvw ``Table`` bound to ``csv_path`` (caller iterates it)."""
    from csvw import TableGroup

    desc = _single_table_descriptor(table_desc, csv_path)
    fd, meta = tempfile.mkstemp(suffix="-metadata.json", dir=str(csv_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(desc, fh)
        with warnings.catch_warnings():
            # Canonical names mirror the RML references verbatim ("cluster index",
            # "#ParentMass", ...); they are not CSVW token-safe, which the library
            # flags — intentional, so the normalized header feeds RML unchanged.
            warnings.filterwarnings("ignore", message="Invalid column name")
            tg = TableGroup.from_file(meta)
        assert isinstance(tg, TableGroup)
        return tg.tables[0]
    finally:
        os.unlink(meta)


def _cell(value) -> str:
    return "" if value is None else str(value)


def normalize(table_desc: dict, csv_path: str | Path, out_path: str | Path) -> int:
    """Write a canonical CSV: variant headers (``titles``) renamed to ``name``.

    Columns described in the schema are renamed and datatype-cast by the csvw
    library; columns present in the CSV but absent from the schema are dropped
    (they trigger the library's "Unspecified column" warning, which we silence
    because describing a subset is intentional). Returns the row count.
    """
    csv_path, out_path = Path(csv_path), Path(out_path)
    names = [c["name"] for c in table_desc["tableSchema"]["columns"]]
    tbl = _load_table(table_desc, csv_path)

    rows: list[list[str]] = []
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Unspecified column")
        for row in tbl.iterdicts():
            rows.append([_cell(row.get(n)) for n in names])

    with out_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(names)
        w.writerows(rows)
    return len(rows)


def validate(table_desc: dict, csv_path: str | Path) -> tuple[bool, str]:
    """Validate datatypes + required columns via the csvw library.

    Consuming every row through ``iterdicts`` exercises the spec's datatype
    casting and required-cell checks; the first violation is reported. Returns
    ``(ok, message)``.
    """
    csv_path = Path(csv_path)
    columns = table_desc["tableSchema"]["columns"]
    declared = {c["titles"] for c in columns if "titles" in c}
    with csv_path.open(newline="", encoding="utf-8") as fh:
        present = set(next(csv.reader(fh), []))
    missing = declared - present
    if missing:
        return False, f"declared titles absent from CSV: {sorted(missing)}"

    tbl = _load_table(table_desc, csv_path)
    n = 0
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Unspecified column")
        try:
            for _ in tbl.iterdicts():
                n += 1
        except Exception as e:  # csvw raises on datatype / required violations
            return False, f"invalid at row ~{n + 1}: {type(e).__name__}: {e}"
    return True, f"valid: {n} rows, {len(columns)} described columns"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _one_table(tables: list[dict], flag: str) -> dict:
    if len(tables) != 1:
        raise SystemExit(f"{flag} requires exactly one table (use --table).")
    return tables[0]


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, help="Write CSVW JSON to file instead of stdout.")
    parser.add_argument("--normalize", type=Path, metavar="OUT.csv",
                        help="Write a canonical CSV (titles->name); needs --csv + one --table.")
    parser.add_argument("--validate", action="store_true",
                        help="Validate datatypes/required columns; needs --csv + one --table.")
    parser.add_argument("--csv", type=Path, help="Input CSV for --normalize / --validate.")
    parser.add_argument("--method", choices=sorted(GNPS_METHODS),
                        help="Restrict to one GNPS annotation method's table set (mn or fbmn), "
                             "mirroring mapping/script.py::gnps_to_dfs.")
    parser.add_argument("--table", help="Restrict to one table (its filename stem).")
    args = parser.parse_args()

    descriptor = build_descriptor(args.method)
    tables = descriptor["tables"]
    if args.table:
        tables = [t for t in tables if Path(t["url"]).stem == args.table]
        if not tables:
            parser.error(f"no table with stem {args.table!r}")
        descriptor = {**descriptor, "tables": tables}

    if args.normalize or args.validate:
        if not args.csv:
            parser.error("--normalize / --validate require --csv.")

    if args.normalize:
        tbl = _one_table(tables, "--normalize")
        n = normalize(tbl, args.csv, args.normalize)
        print(f"[normalize] wrote {args.normalize} ({n} rows)")
        return 0

    if args.validate:
        tbl = _one_table(tables, "--validate")
        ok, msg = validate(tbl, args.csv)
        print(f"[validate] {'OK' if ok else 'FAIL'} — {msg}")
        return 0 if ok else 1

    text = json.dumps(descriptor, indent=2)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
        print(f"[csvw] wrote {args.out}")
    else:
        sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
