"""Give Nextflow (GNPS2) jobs the folder layout of ProteoSAFe (GNPS1) jobs.

GNPS2 jobs keep their results under ``nf_output/`` with their own file names,
so the readers written for ProteoSAFe jobs (``mapping/script.py``,
``collect_gnps_unique.py``, ...) skip them. This script adds the ProteoSAFe
files next to ``nf_output/`` in each job folder of ``gnps_jobs/<pmid>/<task_id>``:

FBMN (``feature_based_molecular_networking_workflow``)::

    FEATURE-BASED-MOLECULAR-NETWORKING-<task8>-view_all_annotations_DB-main.tsv
    DB_result/<task_id>.tsv
    clusterinfo_summary/<task_id>.tsv
    quantification_table_reformatted/<task_id>.csv
    spectra/specs_ms.mgf
    params.xml

Classical networking (``classical_networking_workflow``)::

    METABOLOMICS-SNETS-V2-<task8>-download_clustered_spectra-main.mgf
    result_specnets_DB/<task_id>.tsv
    clusterinfo/<task_id>.clusterinfo
    clusterinfosummarygroup_attributes_withIDs_withcomponentID/<task_id>.tsv
    params.xml

``nf_output/`` is left untouched. ``params.xml`` is written last, so a job
that has it is done and is skipped unless ``--rewrite`` is given. Other
workflows (library search, MASST, ...) have no network to convert.

Run from the repository root::

    python data_retriever/nf_to_proteosafe.py [--rewrite]
"""

import argparse
import os
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd
import yaml
from tqdm import tqdm

DEFAULT_JOBS_DIR = Path(__file__).parent / "gnps_jobs"

NF_LIBRARY_RESULT = Path("nf_output/library/merged_results_with_gnps.tsv")
NF_CLUSTER_SUMMARY = Path("nf_output/networking/clustersummary_with_network.tsv")
NF_FBMN_FEATURE_TABLE = Path("nf_output/clustering/featuretable_reformated.csv")
NF_MN_CLUSTERINFO = Path("nf_output/clustering/clusterinfo.tsv")
NF_SPECTRA = Path("nf_output/clustering/specs_ms.mgf")

FBMN_WORKFLOW = "feature_based_molecular_networking_workflow"
MN_WORKFLOW = "classical_networking_workflow"

# GNPS2 names the feature finding tools apart from ProteoSAFe's QUANT_TABLE_SOURCE
FEATURE_TOOLS = {"MZMINE": "MZMINE2", "MSDIAL5": "MSDIAL"}
# a sample's abundance column is named "<file> Peak area" (or height)
SAMPLE_COLUMN = re.compile(r"\sPeak (?:area|height)\s*$")
# GNPS2 renames MZmine's ion mobility columns; ProteoSAFe keeps MZmine's names
FEATURE_COLUMN_NAMES = {
    "ion_mobility": "row ion mobility",
    "ion_mobility_unit": "row ion mobility unit",
    "ccs": "row CCS",
}
# MS-DIAL alignment columns, which GNPS2 suffixes with "Peak area" like samples
MSDIAL_COLUMNS = {
    "Alignment ID", "Average Rt(min)", "Average Mz", "Metabolite name",
    "Adduct type", "Post curation result", "Fill %", "MS/MS assigned",
    "Reference RT", "Reference m/z", "Formula", "Ontology", "INCHIKEY", "SMILES",
    "Annotation tag (VS1.0)", "RT matched", "m/z matched", "MS/MS matched",
    "Comment", "Manually modified for quantification",
    "Manually modified for annotation", "Isotope tracking parent ID",
    "Isotope tracking weight number", "RT similarity", "m/z similarity",
    "Simple dot product", "Weighted dot product", "Reverse dot product",
    "Matched peaks count", "Matched peaks percentage", "Total score",
    "S/N average", "Spectrum reference file name", "MS1 isotopic spectrum",
    "MS/MS spectrum",
}

_DECIMAL_COMMA = re.compile(r"^-?\d+,\d+(?:[eE][-+]?\d+)?$")
_DECIMAL = re.compile(r"^-?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?$")


def _has_rows(path: Path) -> bool:
    """A job with no library hit leaves an empty table, or a header alone."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return bool(f.readline().strip()) and bool(f.readline().strip())
    except OSError:
        return False


def _fix_decimal_commas(df: pd.DataFrame) -> pd.DataFrame:
    """MZmine run under a comma locale writes 155,08 for 155.08."""
    for col in df.columns:
        values = df[col].dropna().astype(str)
        if (
            not values.empty
            and values.str.match(_DECIMAL_COMMA).any()
            and values.str.match(_DECIMAL).all()
        ):
            df[col] = values.str.replace(",", ".", regex=False).reindex(df.index)
    return df


def _job_params(job_dir: Path) -> dict:
    """Return a job's parameters, with its workflow name."""
    params = yaml.safe_load((job_dir / "job_parameters.yaml").read_text()) or {}
    if not params.get("workflowname"):
        display = job_dir / "workflowdisplay.yaml"
        if display.exists():
            params["workflowname"] = (yaml.safe_load(display.read_text()) or {}).get("name")
    return params


def _write_params_xml(path: Path, params: list[tuple[str, str]]) -> None:
    root = ET.Element("parameters")
    for name, value in params:
        ET.SubElement(root, "parameter", name=name).text = value
    ET.indent(root)
    ET.ElementTree(root).write(path, encoding="UTF-8", xml_declaration=True)


def _link(src: Path, dst: Path) -> None:
    """Hard-link a large file (spectra) into place, copying across filesystems."""
    dst.parent.mkdir(exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def _cluster_summary(job: Path) -> pd.DataFrame:
    """Return the cluster summary without the library hit GNPS2 joins onto it.

    ProteoSAFe ships the hits in their own table only, and readers join them
    back on ``#Scan#``: a second ``#Scan#`` column would break that join.
    """
    library_columns = pd.read_csv(job / NF_LIBRARY_RESULT, sep="\t", nrows=0).columns
    summary = pd.read_csv(job / NF_CLUSTER_SUMMARY, sep="\t", dtype=str)
    summary = summary.drop(
        columns=[c for c in library_columns if c in summary.columns and c != "cluster index"]
    )
    return _fix_decimal_commas(summary)


def convert_fbmn(job: Path, params: dict) -> list[tuple[str, str]]:
    task = job.name
    library = job / NF_LIBRARY_RESULT
    shutil.copyfile(
        library, job / f"FEATURE-BASED-MOLECULAR-NETWORKING-{task[:8]}-view_all_annotations_DB-main.tsv"
    )
    (job / "DB_result").mkdir(exist_ok=True)
    shutil.copyfile(library, job / "DB_result" / f"{task}.tsv")

    features = _fix_decimal_commas(
        pd.read_csv(job / NF_FBMN_FEATURE_TABLE, dtype=str)
    ).drop(columns=["intensity_measure"], errors="ignore").rename(columns=FEATURE_COLUMN_NAMES)
    features = features.drop(
        columns=[c for c in features.columns if SAMPLE_COLUMN.sub("", c) in MSDIAL_COLUMNS]
    )
    sample_cols = [c for c in features.columns if SAMPLE_COLUMN.search(c)]

    summary = _cluster_summary(job)
    # GNPS2 drops the charge and intensity ProteoSAFe reported; the intensity
    # is the feature's abundance summed over the samples
    intensity = features[sample_cols].apply(pd.to_numeric).sum(axis=1)
    summary["sum(precursor intensity)"] = summary["cluster index"].astype(int).map(
        dict(zip(features["row ID"].astype(int), intensity))
    )
    if "precursor charge" not in summary.columns:
        summary["precursor charge"] = None

    (job / "clusterinfo_summary").mkdir(exist_ok=True)
    summary.to_csv(job / "clusterinfo_summary" / f"{task}.tsv", sep="\t", index=False)
    (job / "quantification_table_reformatted").mkdir(exist_ok=True)
    features.to_csv(job / "quantification_table_reformatted" / f"{task}.csv", index=False)

    if (job / NF_SPECTRA).exists():
        _link(job / NF_SPECTRA, job / "spectra" / "specs_ms.mgf")

    xml_params = [("workflow", "FEATURE-BASED-MOLECULAR-NETWORKING")]
    tool = params.get("featurefindingtool")
    if tool:
        xml_params.append(("QUANT_TABLE_SOURCE", FEATURE_TOOLS.get(tool, tool)))
    if params.get("inputfeatures"):
        # ProteoSAFe prefixes uploaded file paths with "f."
        xml_params.append(("quantification_table", f"f.{Path(params['inputfeatures']).name}"))
    return xml_params


def convert_classical(job: Path, params: dict) -> list[tuple[str, str]]:
    task = job.name
    (job / "result_specnets_DB").mkdir(exist_ok=True)
    shutil.copyfile(job / NF_LIBRARY_RESULT, job / "result_specnets_DB" / f"{task}.tsv")

    (job / "clusterinfo").mkdir(exist_ok=True)
    shutil.copyfile(job / NF_MN_CLUSTERINFO, job / "clusterinfo" / f"{task}.clusterinfo")

    summary_dir = job / "clusterinfosummarygroup_attributes_withIDs_withcomponentID"
    summary_dir.mkdir(exist_ok=True)
    _cluster_summary(job).to_csv(summary_dir / f"{task}.tsv", sep="\t", index=False)

    if (job / NF_SPECTRA).exists():
        _link(
            job / NF_SPECTRA,
            job / f"METABOLOMICS-SNETS-V2-{task[:8]}-download_clustered_spectra-main.mgf",
        )

    # clusterinfo names the uploads input_spectra/<file>: ProteoSAFe maps each
    # internal name to the uploaded file as "<internal>|<uploaded>"
    filenames = pd.read_csv(job / NF_MN_CLUSTERINFO, sep="\t", usecols=["#Filename"])
    return [("workflow", "METABOLOMICS-SNETS-V2")] + [
        ("upload_file_mapping", f"{name}|{Path(name).name}")
        for name in filenames["#Filename"].dropna().unique()
    ]


CONVERTERS = {FBMN_WORKFLOW: convert_fbmn, MN_WORKFLOW: convert_classical}


def convert_job(job: Path, rewrite: bool = False) -> str:
    """Convert one Nextflow job folder in place; return what happened."""
    if (job / "params.xml").exists() and not rewrite:
        return "done"
    try:
        params = _job_params(job)
    except (OSError, yaml.YAMLError):
        return "unreadable parameters"
    workflow = params.get("workflowname")
    convert = CONVERTERS.get(workflow)
    if convert is None:
        return f"unsupported workflow {workflow}"
    if not _has_rows(job / NF_LIBRARY_RESULT):
        return "no library hit"

    (job / "params.xml").unlink(missing_ok=True)
    try:
        xml_params = convert(job, params)
    except (OSError, KeyError, ValueError) as exc:
        return f"failed: {exc!r}"
    _write_params_xml(job / "params.xml", xml_params)
    return "converted"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--jobs-dir", type=Path, default=DEFAULT_JOBS_DIR,
        help="Folder of <pmid>/<task_id> GNPS jobs (default: %(default)s).",
    )
    parser.add_argument(
        "--rewrite", action="store_true",
        help="Convert again the jobs that already have a params.xml.",
    )
    args = parser.parse_args()

    jobs = sorted(p.parent for p in args.jobs_dir.glob("*/*/nf_output"))
    outcomes: dict[str, int] = {}
    for job in tqdm(jobs, desc="nextflow jobs", unit="job"):
        outcome = convert_job(job, rewrite=args.rewrite)
        if outcome.startswith("failed"):
            tqdm.write(f"{job}: {outcome}")
            outcome = "failed"
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
    for outcome, count in sorted(outcomes.items(), key=lambda x: -x[1]):
        print(f"{count:4d}  {outcome}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
