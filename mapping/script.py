import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import gc
import json
import resource
import shutil
import sys
import morph_kgc
import mwtab
import numpy as np
import pandas as pd
import os
from pathlib import Path
import re
from tqdm import tqdm
from utils.config import bind_graph
import xml.etree.ElementTree as ET


def _raise_fd_limit() -> None:
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    target = hard if hard != resource.RLIM_INFINITY else 65536
    if soft < target:
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
        except (ValueError, OSError):
            pass


_raise_fd_limit()


_PBAR: tqdm | None = None
_CURRENT_STAGE: str | None = None


def _set_stage(file_id: str | None, stage: str | None) -> None:
    global _CURRENT_STAGE
    _CURRENT_STAGE = stage
    if _PBAR is None:
        return
    if file_id is None or stage is None:
        _PBAR.set_postfix_str("idle", refresh=True)
    else:
        _PBAR.set_postfix_str(f"{file_id}[{stage}]", refresh=True)

MAPPING_FOLDER = "mapping/rml/"

LOGS_LEVEL = "WARNING"

GNPS_JOBS_DIR = Path("data_retriever/gnps_jobs")
MTBLS_DIR = Path("data_retriever/mtbls_study")
MW_DIR = Path("data_retriever/mw_study")

MATCHING_DIR = Path("/home/matthieu/Documents/ICN/metadata_recon/")
# metadata_recon writes one <pmid>_<task_id>.csv per reconciled GNPS job
MATCHING_FILE_RE = re.compile(r"^\d+_[0-9a-fA-F]{32}$")


def _load_matched_sources() -> dict[str, pd.DataFrame]:
    """Map a GNPS task id to the source files reconciled to a MASSIVE collection.

    Each ``metadata_recon/matching`` CSV lists every source file of one job
    with the ``collectionID`` it was reconciled to and the ``match_method``
    that found it. Rows with no ``match_method`` were never matched, so they
    carry no collection and are dropped here. The same task can be listed
    under several PMIDs, so per-task frames are concatenated.
    """
    matched: dict[str, pd.DataFrame] = {}
    if not MATCHING_DIR.exists():
        return matched

    for csv_path in sorted(MATCHING_DIR.glob("*.csv")):
        if not MATCHING_FILE_RE.match(csv_path.stem):
            continue
        task_id = csv_path.stem.split("_", 1)[1]
        df = pd.read_csv(
            csv_path,
            usecols=["mzml", "collectionID", "match_method"],
            dtype=str,
            keep_default_na=True,
        )
        df = df[df["match_method"].notna() & df["collectionID"].notna()]
        if df.empty:
            continue
        df = df[["mzml", "collectionID"]].drop_duplicates()
        prev = matched.get(task_id)
        matched[task_id] = (
            df if prev is None else pd.concat([prev, df]).drop_duplicates()
        )

    return matched


MATCHED_SOURCES = _load_matched_sources()


@dataclass
class Metadata:
    repo: str
    origin: str
    file: Path
    id: str = field(init=False)

    def __post_init__(self):
        if self.repo == "GNPS" and self.origin == "remote":
            job_dir = _gnps_job_dir(self.file)
            self.id = f"{job_dir.parent.name}_{job_dir.name}"
        elif self.repo == "MTBLS":
            # a study ships one MAF file per assay, so the study alone is not unique
            self.id = f"{self.file.parent.name}_{self.file.stem}"
        else:
            self.id = f"{self.file.stem}"

    def __repr__(self) -> str:
        return f"repo={self.repo} origin={self.origin} id={self.id}"


def build_sources_df(
    id_meta: Metadata,
    sources: pd.DataFrame,
    feature_table: str | None = None,
) -> pd.DataFrame:
    """Return a sources table with one row per (collectionID, mzml).

    The collectionID comes from ``metadata_recon/matching``: that folder
    reconciles each job's source files to a MASSIVE collection, file by
    file. Only the files it actually matched (non-empty ``match_method``)
    are kept, so a source that was never reconciled is dropped rather than
    mapped against a guessed collection.
    """
    task_id = _gnps_job_dir(id_meta.file).name

    sources = sources.copy()
    # matching lists bare file names; source tables carry full upload paths
    sources["mzml"] = sources["mzml"].str.rsplit("/", n=1).str[-1]

    matches = MATCHED_SOURCES.get(
        task_id, pd.DataFrame(columns=["mzml", "collectionID"])
    )
    sources = sources.merge(matches, on="mzml", how="inner")

    sources["task_id"] = task_id
    sources["feature_table"] = feature_table

    base = "https://gnps.ucsd.edu/ProteoSAFe"
    default_view = "view_all_annotations_DB"
    sources["download_url"] = (
        f"{base}/DownloadResult?task={task_id}&view={default_view}"
    )

    required = [
        "collectionID",
        "mzml",
        "task_id",
        "feature_table",
        "download_url",
        "annotation_file",
        "NumberHits",
        "id",
    ]
    missing = set(required) - set(sources.columns)
    if missing:
        raise ValueError(f"Missing columns: {missing}")

    return sources


def pan_redu_to_dfs(
    redu_path: str, id_meta: Metadata
) -> dict[str, pd.DataFrame | dict]:
    tqdm.write(f"Parsing Pan-ReDu file: {redu_path}")

    df = pd.read_csv(redu_path, sep="\t", na_values="missing value")

    df = df[df["ATTRIBUTE_DatasetAccession"].str.startswith("MSV")]
    df['filename'] = df['filename'].str.split("/").str[-1]

    df["MassSpectrometer"] = (
        df["MassSpectrometer"].astype(str).str.split("|").str[1].fillna("MS:1000031")
    )
    df["Polarity"] = (
        df["IonizationSourceAndPolarity"].astype(str).str.extract(r"\((.*?)\)")
    )
    df["IonizationSource"] = (
        df["IonizationSourceAndPolarity"]
        .astype(str)
        .str.replace(r"\s*\(.*?\)", "", regex=True)
        .fillna("unknown")
    )

    nodes_values = {
        "iri_source": [
            "NCBITaxonomy",
            "Country",
            "ENVOEnvironmentBiomeIndex",
            "ENVOEnvironmentMaterialIndex",
            "BiologicalSex",
            "LifeStage",
            "HealthStatus",
            "AgeInYears",
        ],
        "iri_ms": [
            "MassSpectrometer",
            "Polarity",
            "IonizationSource"
        ]
    }

    for key, value in nodes_values.items():
        df[key] = df[value].apply(lambda x: "_".join(x.dropna().astype(str)), axis=1)

    df["mzml"] = df["filename"].str.split("/").str[-1]
    df["YearOfAnalysis"] = df["YearOfAnalysis"].astype("Int64")

    return {"pan_redu": df}


GNPS_OPTIONAL_COLUMNS = [
    "superclass",
    "class",
    "subclass",
    "npclassifier_superclass",
    "npclassifier_class",
    "npclassifier_pathway",
    "MQScore",
    "MZErrorPPM",
    "SharedPeaks",
    "MassDiff",
    "Compound_Name",
    "Pubmed_ID",
    "IonMode",
    "Ion_Source",
    "Instrument",
    "Adduct",
    "Precursor_MZ",
    "ExactMass",
    "Charge",
    "CAS_Number",
    "Smiles",
    "INCHI",
    "LibraryQualityString",
    "Organism",
    "InChIKey",
]

# Headers in FBMN quantification CSVs that are NOT per-sample abundance.
# Anything else (and not an "Unnamed: N" artefact) is treated as a sample column.
GNPS_NON_ABUNDANCE_COLS = {
    "row ID", "row m/z", "row retention time",
    "correlation group ID", "annotation network number",
    "auto MS2 verify", "best ion", "identified by n=",
    "neutral M mass", "partners",
    "row CCS", "row ion mobility", "row ion mobility unit",
    "Compound", "Adducts", "Formula", "Score", "Fragmentation Score",
    "Mass Error (ppm)", "Isotope Similarity", "Retention Time (min)",
    "Chromatographic peak width (min)", "Identifications",
    "Anova (p)", "q Value", "Max Fold Change",
    "Highest Mean", "Lowest Mean", "Maximum Abundance", "Minimum CV%",
    "Accepted Compound ID", "Compound Link", "Isotope Distribution",
    "Molecular Formula", "Neutral mass", "Retention Time Error (mins)",
    "Low abundant", "Charge",
}


# Some MetaboLights MAF tables are latin-1 rather than UTF-8 (e.g. "(±)9-HpODE").
TEXT_ENCODINGS = ("utf-8", "latin-1")


def _has_header(path: Path) -> bool:
    """A GNPS job with no library hits leaves a result table with no header."""
    for encoding in TEXT_ENCODINGS:
        try:
            with open(path, encoding=encoding) as f:
                return bool(f.readline().strip())
        except UnicodeDecodeError:
            continue
        except OSError:
            return False
    return False


def _first_file(folder: Path, suffixes: set[str]) -> Path | None:
    if not folder.exists():
        return None
    return next((f for f in folder.iterdir() if f.suffix in suffixes), None)


def _gnps_job_dir(file: Path) -> Path:
    """Return the GNPS job root directory for a result file.

    Molecular networking jobs were re-downloaded to also get the raw
    ``.mgf`` spectra; in that re-downloaded layout the annotation results
    table lives one level deeper, under a ``result_specnets_DB`` folder,
    instead of directly in the job folder.
    """
    parent = file.parent
    return parent.parent if parent.name == "result_specnets_DB" else parent


def _write_full_gnps_mapping(merge_mapping: str, extra_template: str) -> str:
    with open(f"{MAPPING_FOLDER}{extra_template}") as f:
        merge_mapping += f.read()
    with open(f"{MAPPING_FOLDER}FULL_GNPS.ttl", "w") as f:
        f.write(merge_mapping)
    return "FULL_GNPS.ttl"


def _build_sources(
    base: pd.DataFrame,
    df: pd.DataFrame,
    file: str,
    id_meta: Metadata,
    rename: dict[str, str],
    feature_table: str | None = None,
) -> pd.DataFrame:
    sources_df = base.copy()
    sources_df["annotation_file"] = file
    sources_df.rename(columns=rename, inplace=True)
    sources_df = sources_df.merge(
        df[["#Scan#", "NumberHits"]],
        left_on="id",
        right_on="#Scan#",
        how="inner",
    ).drop(columns=["#Scan#"])
    return build_sources_df(id_meta, sources_df, feature_table)


def _annotate_gnps_df(df: pd.DataFrame, task_id: str) -> None:
    for col in GNPS_OPTIONAL_COLUMNS:
        if col not in df.columns:
            df[col] = None
    
    if 'NumberHits' not in df.columns:
        df['NumberHits'] = 1

    if not df["Ion_Source"].isnull().all():
        df["Chromatography"] = np.where(
            df["Ion_Source"].str.contains("-"),
            df["Ion_Source"].str.split("-").str[0],
            "",
        )
        df["Ion_Source"] = df["Ion_Source"].str.split("-").str[-1]

    df["task_id"] = task_id


def gnps_to_dfs(
    file: str, id_meta: Metadata, materialize_abundance: bool = True
) -> tuple[dict[str, pd.DataFrame | dict], str]:
    with open(f"{MAPPING_FOLDER}GNPS.ttl") as f:
        merge_mapping = f.read() + "\n"

    df = pd.read_csv(file, sep="\t", na_values=["", " ", "N/A"])

    # a job with no library hits still ships the annotation table, header only
    if df.empty:
        raise NothingToMap(f"No annotations in {file}")

    if "#Scan#" not in df.columns:
        raise ValueError(f"#Scan# column is required for {id_meta}")
    
    task_id = _gnps_job_dir(id_meta.file).name
    _annotate_gnps_df(df, task_id)

    if id_meta.origin != "remote":
        with open(f"{MAPPING_FOLDER}FULL_GNPS.ttl", "w") as f:
            f.write(merge_mapping)
        return {"gnps_data": df}, "FULL_GNPS.ttl"

    is_mn = Path(file).parent.name == "result_specnets_DB"

    job_folder = _gnps_job_dir(Path(file))
    summary_folder = job_folder / (
        "clusterinfosummarygroup_attributes_withIDs_withcomponentID"
        if is_mn
        else "clusterinfo_summary"
    )

    def _read_summary() -> pd.DataFrame:
        summary_path = _first_file(summary_folder, {".clustersummary", ".tsv"})
        if summary_path is None:
            raise FileNotFoundError(
                f"No summary file found in {summary_folder} for {id_meta}"
            )
        return pd.read_csv(summary_path, sep="\t", na_values=["", " ", "N/A"])

    def _read_params() -> ET.Element:
        return ET.parse(job_folder / "params.xml").getroot()

    def _read_secondary() -> pd.DataFrame:
        if is_mn:
            return pd.read_csv(
                next((job_folder / "clusterinfo").glob("*.clusterinfo")), sep="\t"
            )
        
        # some jobs were downloaded without the reformatted table; the raw
        # quantification_table/ carries the same columns
        quantification_path = next(
            (
                p
                for folder in (
                    "quantification_table_reformatted",
                    "quantification_table",
                )
                if (p := _first_file(job_folder / folder, {".csv"})) is not None
            ),
            None,
        )
        if quantification_path is None:
            return pd.DataFrame()
        return pd.read_csv(quantification_path)

    with ThreadPoolExecutor(max_workers=3) as ex:
        summary_future = ex.submit(_read_summary)
        params_future = ex.submit(_read_params)
        secondary_future = ex.submit(_read_secondary)
        summary_df = summary_future.result()
        params_root = params_future.result()
        secondary_df = secondary_future.result()

    summary_df["task_id"] = task_id
    summary_df["cluster index"] = summary_df["cluster index"].astype(int)
    df["#Scan#"] = df["#Scan#"].astype(int)

    if is_mn:
        scan_filter = df[["#Scan#"]]
        summary_df = summary_df.merge(
            scan_filter, left_on="cluster index", right_on="#Scan#", how="inner"
        ).drop(columns=["#Scan#"])

        cluster_df = secondary_df.merge(
            scan_filter, left_on="#ClusterIdx", right_on="#Scan#", how="inner"
        ).drop(columns=["#Scan#"])
        cluster_df["task_id"] = task_id
        cluster_df["#ClusterIdx"] = cluster_df["#ClusterIdx"].astype(int)

        file_map = {}
        for mapping in params_root.findall(
            ".//parameter[@name='upload_file_mapping']"
        ):
            local, real = mapping.text.split("|", 1)
            file_map[local] = real
        cluster_df.rename(columns={'#Filename': 'internal_filename'}, inplace=True)
        cluster_df["internal_filename"] = cluster_df["internal_filename"].apply(lambda x: x.replace("inputspectra/", ""))
        cluster_df["#Filename"] = cluster_df["internal_filename"].apply(lambda x: file_map[x])

        sources_df = _build_sources(
            cluster_df[["#ClusterIdx", "#Filename", "internal_filename"]],
            df,
            file,
            id_meta,
            rename={"#Filename": "mzml", "#ClusterIdx": "id"},
        )

        template = _write_full_gnps_mapping(merge_mapping, "MN_GPNS.ttl")
        return {
            "gnps_data": df,
            "cluster_info": cluster_df,
            "cluster_summary": summary_df,
            "sources": sources_df,
        }, template

    quant_el = params_root.find(".//parameter[@name='QUANT_TABLE_SOURCE']")
    software_name = quant_el.text if quant_el is not None else None
    summary_df["software"] = software_name

    if 'SumPeakIntensity' not in summary_df.columns:
        summary_df['SumPeakIntensity'] = summary_df['sum(precursor intensity)']

    ft = params_root.find(".//parameter[@name='quantification_table']")
    feature_table = ft.text[2:] if ft is not None and ft.text is not None else None

    abundance_df = secondary_df
    # some quantification tables ship the row ids only, with no per-sample columns
    abundance_cols: list[str] = []
    if not abundance_df.empty:
        cols = abundance_df.columns.to_series()
        keep_mask = (
            ~cols.isin(GNPS_NON_ABUNDANCE_COLS)
            & ~cols.str.match(r'^Unnamed:\s*\d+$')
        )
        abundance_cols = abundance_df.columns[keep_mask].tolist()

    if abundance_df.empty or not abundance_cols:
        sources_df = df[["#Scan#"]].copy()
        sources_df['mzml'] = None
        sources_df = _build_sources(
            sources_df,
            df,
            file,
            id_meta,
            rename={"#Scan#": "id"},
            feature_table=feature_table,
        )
        abundance_df = pd.DataFrame(columns=["row ID", "row m/z", "row retention time", "mzml","abundance"])
        
    else:
        id_cols = ['row ID', 'row m/z', 'row retention time']
        abundance_df = abundance_df[[c for c in id_cols if c in abundance_df.columns] + abundance_cols]
        abundance_df.columns = abundance_df.columns.str.replace(
            r'\s*Peak (?:area|height)\s*$', '', regex=True
        ).str.strip()
        abundance_df = abundance_df.melt(
            id_vars=["row ID", "row m/z", "row retention time"],
            var_name="mzml",
            value_name="abundance",
        )
        abundance_df["abundance"] = pd.to_numeric(abundance_df["abundance"], errors="raise")
        abundance_df = abundance_df[abundance_df["abundance"] > 0]

        sources_df = _build_sources(
            abundance_df[["row ID", "mzml"]],
            df,
            file,
            id_meta,
            rename={"row ID": "id"},
            feature_table=feature_table,
        )

        if not materialize_abundance:
            # the sources table already carries the (row ID, mzml) pairs, so
            # blanking these keeps the feature rows without the per-sample values
            abundance_df["mzml"] = None
            abundance_df["abundance"] = None

    abundance_df["task_id"] = task_id
    abundance_df["software"] = software_name
    template = _write_full_gnps_mapping(merge_mapping, "FBMN_GNPS.ttl")
    return {
        "gnps_data": df,
        "fbmn_cluster_summary": summary_df,
        "fbmn_abundance": abundance_df,
        "sources": sources_df,
    }, template


def maf_to_dfs(maf_file: str, id_meta: Metadata) -> dict[str, pd.DataFrame | dict]:
    maf_path = Path(maf_file)
    for encoding in TEXT_ENCODINGS:
        try:
            df = pd.read_csv(maf_path, sep="\t", encoding=encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise NothingToMap(f"{maf_path} is not readable as text")
    # SML_ID only counts rows within one MAF file, so on its own it makes row N
    # of every study collapse onto the same URIs once the KGs are merged.
    df["SML_ID"] = pd.Series(range(1, len(df) + 1))
    df["study_id"] = maf_path.parent.name
    df["maf_file"] = maf_path.stem
    df["annotation_file"] = str(maf_file)

    return {"mtbls_data": df}


# Metabolite columns MW.ttl references. Studies routinely ship only a subset,
# and a reference to a column that is absent aborts the materialization.
MW_METABOLITE_COLUMNS = [
    "moverz_quant",
    "ri",
    "ri_type",
    "pubchem_id",
    "inchi_key",
    "kegg_id",
    "other_id",
    "other_id_type",
]


def _iter_mwtab_documents(mw_file: Path):
    """Yield every analysis contained in a Metabolomics Workbench export.

    A study with several analyses is downloaded as concatenated JSON documents
    inside a single file. ``mwtab.read_files`` rejects those with "Unknown file
    format", and even where it succeeds taking the first item silently drops
    every analysis but one, so decode the documents one by one.
    """
    text = mw_file.read_text()
    decoder = json.JSONDecoder()
    idx = 0
    found = False
    while idx < len(text):
        try:
            _, end = decoder.raw_decode(text, idx)
        except ValueError:
            break
        mwtabfile = mwtab.mwtab.MWTabFile(str(mw_file))
        mwtabfile.read_from_str(text[idx:end])
        found = True
        yield mwtabfile
        idx = end
        while idx < len(text) and text[idx].isspace():
            idx += 1

    if not found:
        # not JSON at all: fall back to the plain mwTab reader
        yield from mwtab.read_files([str(mw_file)])


class NothingToMap(Exception):
    """The source file holds no annotation table to map."""


def _normalize_mw_table(df: pd.DataFrame) -> pd.DataFrame:
    """Some studies label the metabolite column ``metabolite_name``."""
    if "Metabolite" not in df.columns and "metabolite_name" in df.columns:
        df = df.rename(columns={"metabolite_name": "Metabolite"})
    return df


def mw_to_dfs(mw_file: str, id_meta: Metadata) -> dict[str, pd.DataFrame | dict]:
    metabolite_frames: list[pd.DataFrame] = []
    data_frames: list[pd.DataFrame] = []

    for mwtabfile in _iter_mwtab_documents(Path(mw_file)):
        header = mwtabfile.get("METABOLOMICS WORKBENCH", {})
        study_id = header.get("STUDY_ID", "")
        analysis_id = header.get("ANALYSIS_ID", "")

        # NMR analyses describe their acquisition under "NM" instead of "MS".
        acquisition = mwtabfile.get("MS") or mwtabfile.get("NM") or {}

        metabolites = _normalize_mw_table(mwtabfile.get_table_as_pandas("Metabolites"))
        if metabolites.empty or "Metabolite" not in metabolites.columns:
            continue
        for col in MW_METABOLITE_COLUMNS:
            if col not in metabolites.columns:
                metabolites[col] = None
        metabolites["study_id"] = study_id
        metabolites["analysis_id"] = analysis_id
        metabolites["instrument"] = acquisition.get("INSTRUMENT_NAME", "")
        metabolites["ion_mode"] = acquisition.get("ION_MODE", "")
        metabolites["annotation_file"] = str(mw_file)
        metabolite_frames.append(metabolites)

        data = _normalize_mw_table(mwtabfile.get_table_as_pandas("Data"))
        if data.empty or "Metabolite" not in data.columns:
            continue
        sample_cols = [c for c in data.columns if c != "Metabolite"]
        data_long = data.melt(
            id_vars=["Metabolite"],
            value_vars=sample_cols,
            var_name="sample",
            value_name="abundance",
        )
        data_long["abundance"] = pd.to_numeric(data_long["abundance"], errors="coerce")
        data_long.dropna(subset=["abundance"], inplace=True)
        data_long["study_id"] = study_id
        data_long["analysis_id"] = analysis_id
        data_frames.append(data_long)

    if not metabolite_frames:
        # raw-data-only studies carry no MS_METABOLITE_DATA/NMR_* section
        raise NothingToMap(f"No metabolite table found for {id_meta}")

    mw_data = (
        pd.concat(data_frames, ignore_index=True)
        if data_frames
        else pd.DataFrame(
            columns=["Metabolite", "sample", "abundance", "study_id", "analysis_id"]
        )
    )

    return {
        "mw_metabolites": pd.concat(metabolite_frames, ignore_index=True),
        "mw_data": mw_data,
    }


def mapping_create_and_run(
    kg_path: Path,
    template: str,
    dfs: dict[str, pd.DataFrame | dict],
    file_id: str | None = None,
):
    if kg_path.exists():
        os.remove(kg_path)

    folder_path = Path("mapping/tmp/")
    if folder_path.exists():
        shutil.rmtree(folder_path)
    folder_path.mkdir()
    for var, df in dfs.items():
        if isinstance(df, dict):
            csv_path = f"{folder_path}/{var}.json"
            with open(csv_path, "w") as fp:
                json.dump(df, fp, indent=2)
        else:
            csv_path = f"{folder_path}/{var}.csv"
            df.to_csv(csv_path, index=False)

    del dfs

    config = f"""
    [CONFIGURATION]
    # INPUT
    na_values=#N/A,N/A,#N/A N/A,n/a,NA,<NA>,#NA,NULL,null,NaN,nan,None,nul,missing value,not specified,,
    # number_of_processes=8

    # LOGS
    logging_level={LOGS_LEVEL}
    logs_file=

    udfs=utils/udf.py

    [DataSource]
    mappings: {MAPPING_FOLDER}{template}
    """
    base = "https://ns.inria.fr/metaboKG/data/"

    _set_stage(file_id, "materializing")
    final_kg = morph_kgc.materialize(config)

    final_kg = bind_graph(final_kg)

    _set_stage(file_id, "serializing")
    final_kg.serialize(kg_path, format="turtle", base=base)


def router(file, id_meta: Metadata, materialize_abundance: bool = True):
    repo = id_meta.repo
    if repo == "GNPS":
        return gnps_to_dfs(file, id_meta, materialize_abundance)
    elif repo == "REDU":
        return pan_redu_to_dfs(file, id_meta), "PanRedu.ttl"
    elif repo == "MW":
        return mw_to_dfs(file, id_meta), "MW.ttl"
    elif repo == "MTBLS":
        return maf_to_dfs(file, id_meta), "MTBLS.ttl"
    else:
        tqdm.write(f"Unsupported file format: {file}")
        sys.exit(1)


def process_file(
    file: Path,
    id_meta: Metadata,
    materialize: bool = True,
    save: bool = True,
    rewrite: bool = False,
    materialize_abundance: bool = True,
) -> None:
    kg_name = f"{id_meta.id}.ttl"
    kg_path = Path(f"mapping/kg/{kg_name}")
    csv_folder = Path(f"mapping/csv_output/{id_meta.repo}/{id_meta.id}")

    if (
        "38123557" in str(_gnps_job_dir(id_meta.file).parent)
    ):  # Open access repository-scale propagated nearest neighbor suspect spectral library for untargeted metabolomics
        kg_name = f"{id_meta.id}_GNPS.ttl"
    done_path = kg_path if materialize else csv_folder
    if done_path.exists() and not rewrite:
        return
    if "METABOLOMICS-SNETS-MZMINE" in str(id_meta.file):
        return

    _set_stage(id_meta.id, "preprocessing")
    try:
        dfs, template = router(file, id_meta, materialize_abundance)
    except NothingToMap as exc:
        tqdm.write(f"Skipping {id_meta}: {exc}")
        return
    if save:
        _set_stage(id_meta.id, "saving")
        folder_path = str(csv_folder)
        os.makedirs(folder_path, exist_ok=True)
        for var, df in dfs.items():
            if isinstance(df, dict):
                csv_path = f"{folder_path}/{var}.json"
                with open(csv_path, "w") as fp:
                    json.dump(df, fp, indent=2)
            else:
                csv_path = f"{folder_path}/{var}.csv"
                df.to_csv(csv_path, index=False)
    if materialize:
        mapping_create_and_run(kg_path, template, dfs, file_id=id_meta.id)


def iterate_local_sources(
    materialize: bool = True,
    save: bool = True,
    rewrite: bool = False,
    origin: str = "remote",
    materialize_abundance: bool = True,
):
    processed_files: list[str] = []

    repositories = [
        # {"repo": "GNPS", "root": GNPS_JOBS_DIR, "pattern": "*/*/*.tsv"},
        # Molecular networking jobs were re-downloaded to also get the raw
        # .mgf spectra; the annotation results table now lives under
        # result_specnets_DB/ instead of directly in the job folder.
        {"repo": "GNPS", "root": GNPS_JOBS_DIR, "pattern": "*/*/result_specnets_DB/*.tsv"},
        {"repo": "GNPS", "root": GNPS_JOBS_DIR, "pattern": "*/*/FEATURE-BASED*.tsv"},
        #{"repo": "MTBLS", "root": MTBLS_DIR, "pattern": "*/*maf.tsv"},
        #{"repo": "MW", "root": MW_DIR, "pattern": "*/*.json"},
    ]

    # only jobs reconciled in metadata_recon/matching carry a collectionID
    known_task_ids = set(MATCHED_SOURCES)

    tasks: list[tuple[str, Path]] = []
    for repo_info in repositories:
        repo_name = repo_info["repo"]
        for file_path in repo_info["root"].glob(repo_info["pattern"]):
            #print(file_path)
            if not file_path.is_file() or not _has_header(file_path):
                continue
            # a job with no matching CSV has no collection to attach to
            if (
                repo_name == "GNPS"
                and _gnps_job_dir(file_path).name not in known_task_ids
            ):
                continue
            print(file_path)
            tasks.append((repo_name, file_path))

    global _PBAR
    pbar = tqdm(
        tasks,
        total=len(tasks),
        desc="jobs",
        unit="job",
        dynamic_ncols=True,
        colour="green",
        smoothing=0.1,
        bar_format=(
            "{desc}: {percentage:3.0f}%|{bar}| "
            "{n_fmt}/{total_fmt} "
            "[{elapsed}<{remaining}, {rate_fmt}] {postfix}"
        ),
    )
    _PBAR = pbar
    try:
        for repo_name, file_path in pbar:
            id_meta = Metadata(repo_name, origin, file_path)
            process_file(
                file_path,
                id_meta,
                materialize=materialize,
                save=save,
                rewrite=rewrite,
                materialize_abundance=materialize_abundance,
            )
            _set_stage(None, None)
            gc.collect()
            processed_files.append(str(file_path))
    finally:
        pbar.close()
        _PBAR = None

    return processed_files


def metadata_source(rewrite: bool = True, materialize: bool = True):
    metadata_path = Path("test/data/redu_metadata.tsv")
    id_meta = Metadata("REDU", "local", metadata_path)
    process_file(metadata_path, id_meta, materialize=materialize, rewrite=rewrite)


SOURCE_CHOICES = ("metadata", "local", "both")


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="mapping.script",
        description="Generate TTL knowledge graphs from local and/or metadata sources.",
    )
    parser.add_argument(
        "--source",
        choices=SOURCE_CHOICES,
        default="local",
        help="Which source(s) to map: 'metadata' (ReDU metadata), "
             "'local' (GNPS jobs), or 'both'. Default: local.",
    )
    parser.add_argument(
        "--rewrite",
        action="store_true",
        help="Overwrite existing KG files instead of skipping them.",
    )
    parser.add_argument(
        "--csv-only",
        action="store_true",
        help="Only write the intermediate CSV/JSON tables to "
             "mapping/csv_output/, skipping the RML mapping and TTL "
             "materialization.",
    )
    parser.add_argument(
        "--no-abundance",
        action="store_true",
        help="Do not materialize the per-sample abundance values of FBMN "
             "quantification tables; the feature rows are still mapped, but "
             "without their sample and abundance columns.",
    )
    args = parser.parse_args()

    materialize = not args.csv_only

    if args.source in ("metadata", "both"):
        metadata_source(rewrite=args.rewrite, materialize=materialize)
    if args.source in ("local", "both"):
        iterate_local_sources(
            rewrite=args.rewrite,
            materialize=materialize,
            materialize_abundance=not args.no_abundance,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
