import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import dataclass, field
from functools import lru_cache
import gc
import gzip
import io
import json
import re
import resource
import shutil
import subprocess
import sys
import time
from urllib.parse import quote
from uuid import NAMESPACE_URL, uuid5
import morph_kgc
import mwtab
import numpy as np
import pandas as pd
import os
from pathlib import Path
import requests
from rdkit import Chem, RDLogger
from rdkit.Chem import Descriptors
import shortuuid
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

PAPERS_CSV = Path("data_retriever/papers_summary.csv")

# spectral_matching/batch_similar_spectra.py: every (task, MASSIVE dataset)
# result streamed into one JSON list, one record per line
ALL_MATCHES_JSON = Path("spectral_matching/similarity_results/all_matches.json")
SPECTRUM_MATCHES_CSV = Path("mapping/csv_output/spectrum_matches.csv")
# one row per paper of the matched tasks, joined to the matches on pmid
SPECTRUM_MATCH_PAPERS_CSV = Path("mapping/csv_output/spectrum_match_papers.csv")


def _is_gnps2(job_dir: Path) -> bool:
    """GNPS2 (gnps2.org) jobs carry job_parameters.yaml, GNPS1 ones do not."""
    return (job_dir / "job_parameters.yaml").exists()


def _gnps_spectrum_usi(task_id: str, scan, gnps2: bool = False) -> str:
    """USI of one clustered spectrum of a GNPS task.

    ``scan`` is the cluster index (MN) or the row ID (FBMN), which is the
    ``SCANS`` field of the task's clustered MGF: ``spectra/specs_ms.mgf`` on
    GNPS1, ``nf_output/clustering/specs_ms.mgf`` on GNPS2.
    """
    if gnps2:
        return f"mzspec:GNPS2:TASK-{task_id}-nf_output/clustering/specs_ms.mgf:scan:{scan}"
    return f"mzspec:MassIVE:TASK-{task_id}-spectra/specs_ms.mgf:scan:{scan}"


SPECTRUM_IRI_PREFIX = "https://ns.inria.fr/metaboKG/data/msn-spectrum/"
SPECTRUM_MATCH_IRI_PREFIX = "https://ns.inria.fr/metaboKG/data/spectrum-match/"


def _spectrum_iri(usi: str) -> str:
    """IRI morph-kgc mints for a spectrum USI.

    spectrum_match.ttl uses the ``msn-spectrum/{usi}`` template, which
    percent-encodes the USI with ``quote(usi, safe='')``; the same IRIs are
    read back by virtuoso/spectrum_match_cosine.sql.
    """
    return f"{SPECTRUM_IRI_PREFIX}{quote(usi, safe='')}"


def _spectrum_match_uuid(gnps_usi: str, massive_usi_scan: str) -> str:
    """Reifier suffix of a GNPS -> MASSIVE match, minted as ``shortuuid_uri``.

    Same uuid5 + shortuuid scheme as ``utils/udf.py:shortuuid_uri``, hashed
    over the spectrum-match prefix and the ``gnps_usi massive_usi_scan`` pair;
    the prefix is prepended by virtuoso/spectrum_match_cosine.sql.
    """
    digest = uuid5(NAMESPACE_URL, f"{SPECTRUM_MATCH_IRI_PREFIX}{gnps_usi} {massive_usi_scan}")
    return shortuuid.encode(digest)


def _gnps_download_url(task_id: str, gnps2: bool) -> str:
    """Status page of the task, on GNPS2 or on GNPS1 (ProteoSAFe)."""
    if gnps2:
        return f"https://gnps2.org/status?task={task_id}"
    return f"https://gnps.ucsd.edu/ProteoSAFe/status.jsp?task={task_id}"


def _load_papers() -> pd.DataFrame:
    """Index the papers by PMID."""
    if not PAPERS_CSV.exists():
        return pd.DataFrame(columns=["doi", "title", "abstract"])
    return pd.read_csv(
        PAPERS_CSV, usecols=["pmid", "doi", "title", "abstract"], dtype=str
    ).set_index("pmid")


def _linked_usis() -> set[str]:
    """Return the raw file USIs a job or study reached.

    GNPS: the raw files a GNPS spectrum was matched to, read from
    ``spectrum_matches.csv`` (``massive_mzml_usi``) in chunks, since the file
    holds tens of millions of hits. MetaboLights and Metabolomics Workbench:
    the raw files of the mapped studies (``mtbls_files.csv``, ``mw_files.csv``).
    """
    usis: set[str] = set()
    if SPECTRUM_MATCHES_CSV.exists():
        for chunk in pd.read_csv(
            SPECTRUM_MATCHES_CSV, usecols=["massive_mzml_usi"], dtype=str,
            chunksize=5_000_000,
        ):
            usis.update(chunk["massive_mzml_usi"].dropna().unique())
    for files_csv in [
        *Path("mapping/csv_output/MTBLS").glob("*/mtbls_files.csv"),
        *Path("mapping/csv_output/MW").glob("*/mw_files.csv"),
    ]:
        usis.update(pd.read_csv(files_csv, usecols=["USI"], dtype=str)["USI"].dropna())
    return usis


PAPERS = _load_papers()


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


def _doi_url(pmid: str) -> str | None:
    """DOI URL of a paper, None when its DOI is unknown."""
    doi = PAPERS["doi"].get(pmid)
    return f"https://doi.org/{doi}" if isinstance(doi, str) else None


def build_sources_df(
    id_meta: Metadata,
    annotated: pd.DataFrame,
    feature_table: str | None = None,
) -> pd.DataFrame:
    """Return a sources table with one row per annotated GNPS spectrum.

    It holds no sample nor raw file: a GNPS spectrum reaches the MASSIVE raw
    files only through ``spectrum_matches.csv``, keyed on the same ``USI``.
    """
    job_dir = _gnps_job_dir(id_meta.file)
    task_id = job_dir.name
    gnps2 = _is_gnps2(job_dir)

    sources = annotated[["#Scan#", "NumberHits", "USI"]].drop_duplicates("#Scan#")
    sources = sources.rename(columns={"#Scan#": "id"})
    sources["task_id"] = task_id
    sources["pmid"] = job_dir.parent.name
    sources["doi_url"] = _doi_url(job_dir.parent.name)
    sources["feature_table"] = feature_table
    sources["download_url"] = _gnps_download_url(task_id, gnps2)
    return sources.reset_index(drop=True)


def pan_redu_to_dfs(
    redu_path: str, id_meta: Metadata
) -> dict[str, pd.DataFrame | dict]:
    tqdm.write(f"Parsing Pan-ReDu file: {redu_path}")

    df = pd.read_csv(redu_path, sep="\t", na_values="missing value")

    # df = df[df["ATTRIBUTE_DatasetAccession"].str.startswith("MSV")]
    # only the samples a mapped GNPS job reached belong in the graph
    df = df[df["USI"].isin(_linked_usis())]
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

#################################################################
# ChEBI resolution of GNPS library compounds
#################################################################

# ChEBI release tables, and UniChem's ChEBI (src 7) to PubChem CID (src 22) map
CHEBI_DIR = Path("data_retriever/chebi")
CHEBI_FLAT_FILES = "https://ftp.ebi.ac.uk/pub/databases/chebi/flat_files/"
CHEBI_TABLES = ("compounds", "structures", "database_accession", "names", "secondary_ids")
UNICHEM_CHEBI_PUBCHEM = (
    "https://ftp.ebi.ac.uk/pub/databases/chembl/UniChem/data/"
    "wholeSourceMapping/src_id7/src7src22.txt.gz"
)

# How the ChEBI entry was found, strongest first; every route fills ``chebi``.
# Pubmed_ID mostly holds PubChem CIDs, but where an InChIKey allows a check,
# 16% of its ChEBI hits have another skeleton (vs 3% for CAS and names).
CHEBI_ROUTES = ("inchikey", "chebi_id", "cas", "pubchem_cid", "name")

_CHEBI_INDEX: dict[str, dict[str, int]] | None = None

INCHIKEY_RE = re.compile(r"[A-Z]{14}-[A-Z]{10}-[A-Z]")
CHEBI_ID_RE = re.compile(r"CHEBI:(\d+)", re.IGNORECASE)
CAS_RE = re.compile(r"(\d{2,7})-(\d{2})-(\d)")
# analog and suspect hits name a relative of the compound, not the compound
ANALOG_NAME_RE = re.compile(
    r"^(suspect related to|candidate)\b|delta m/?z|delta mass", re.IGNORECASE
)
# "Spectral Match to <name> from NIST14"
NIST_NAME_RE = re.compile(r"^Spectral Match to (.+) from NIST\d*$", re.IGNORECASE)
# "Massbank:PR300303 <name>|<synonym>", "ReSpect:PT208710 <name>"
DB_PREFIX_RE = re.compile(r"^[A-Za-z]+:[A-Za-z0-9_-]+\s+")
NULL_VALUES = {"", "n/a", "na", "nan", "none", "null", "no data", "0", "-"}


def _download(url: str, dest: Path) -> Path:
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        tqdm.write(f"Downloading {url}")
        with requests.get(url, stream=True, timeout=300) as r:
            r.raise_for_status()
            tmp = dest.with_suffix(dest.suffix + ".part")
            with open(tmp, "wb") as f:
                shutil.copyfileobj(r.raw, f, length=16 * 1024 * 1024)
            tmp.rename(dest)
    return dest


def _unique_map(keys: pd.Series, ids: pd.Series) -> dict[str, int]:
    """Keys that point to exactly one ChEBI compound; ambiguous ones are dropped."""
    pairs = pd.DataFrame({"key": keys, "id": ids}).dropna().drop_duplicates()
    pairs = pairs[pairs["key"] != ""]
    return dict(pairs.drop_duplicates("key", keep=False).itertuples(index=False))


def _normalize_name(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip().lower()


def _chebi_index() -> dict[str, dict[str, int]]:
    """Lookup tables from each identifier kind to a ChEBI compound number.

    Built once from the ChEBI flat files, which hold primary IDs only; old
    (secondary) IDs found in compound names go through ``secondary``.
    """
    global _CHEBI_INDEX
    if _CHEBI_INDEX is not None:
        return _CHEBI_INDEX
    path = {
        t: _download(f"{CHEBI_FLAT_FILES}{t}.tsv.gz", CHEBI_DIR / f"{t}.tsv.gz")
        for t in CHEBI_TABLES
    }
    unichem = _download(UNICHEM_CHEBI_PUBCHEM, CHEBI_DIR / "src7src22.txt.gz")

    def read(table, cols):
        return pd.read_csv(path[table], sep="\t", usecols=cols, dtype=str, keep_default_na=False)

    compounds = read("compounds", ["id", "name", "stars"])
    compounds["id"] = compounds["id"].astype(int)
    stars = compounds.set_index("id")["stars"].replace("", "0").astype(int)

    structures = read("structures", ["compound_id", "standard_inchi_key", "smiles"])
    structures["compound_id"] = structures["compound_id"].astype(int)
    structures["stars"] = structures["compound_id"].map(stars).fillna(0)
    best = structures.sort_values(["stars", "compound_id"], ascending=[False, True])
    keyed = structures[structures["standard_inchi_key"] != ""].drop_duplicates()
    keyed = keyed.sort_values(["stars", "compound_id"], ascending=[False, True])
    inchikey = dict(
        keyed.drop_duplicates("standard_inchi_key")[["standard_inchi_key", "compound_id"]]
        .itertuples(index=False)
    )
    smiles_map = dict(
        best[best["smiles"].fillna("") != ""]
        .drop_duplicates("compound_id")[["compound_id", "smiles"]]
        .itertuples(index=False)
    )

    accessions = read("database_accession", ["compound_id", "accession_number", "type"])
    cas = accessions[accessions["type"] == "CAS"]
    cas_map = _unique_map(cas["accession_number"].str.strip(), cas["compound_id"].astype(int))

    xref = pd.read_csv(unichem, sep="\t", skiprows=1, names=["chebi", "cid"], dtype=str)
    cid_map = _unique_map(
        xref["cid"].str.strip(), xref["chebi"].str.removeprefix("CHEBI:").astype(int)
    )

    names = read("names", ["compound_id", "name", "ascii_name"])
    all_names = pd.concat(
        [
            pd.DataFrame({"name": compounds["name"], "id": compounds["id"]}),
            pd.DataFrame({"name": names["name"], "id": names["compound_id"].astype(int)}),
            pd.DataFrame({"name": names["ascii_name"], "id": names["compound_id"].astype(int)}),
        ]
    )
    name_map = _unique_map(all_names["name"].map(_normalize_name), all_names["id"])

    secondary = read("secondary_ids", ["compound_id", "secondary_id"]).astype(int)
    primary = dict(zip(secondary["secondary_id"], secondary["compound_id"]))
    primary.update({i: i for i in compounds["id"]})

    _CHEBI_INDEX = {
        "inchikey": inchikey,
        "cas": cas_map,
        "pubchem_cid": cid_map,
        "name": name_map,
        "primary": primary,
        "smiles": smiles_map,
    }
    return _CHEBI_INDEX


def _clean(value) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip().strip('"').strip()
    return None if value.lower() in NULL_VALUES else value


# Canonical adduct formula: no brackets, no trailing charge (MS:1002813
# defines it as M+X or M-X), e.g. "[M+H]+" -> "M+H", "M-H20-H" -> "M-H2O-H"
ADDUCT_RE = re.compile(r"^(?:2M|M)(?:[+-][A-Za-z0-9]+)+$")


def _normalize_adduct(value) -> str | None:
    """Canonical adduct formula from a free-text modifications/adduct cell."""
    value = _clean(value)
    if not value:
        return None
    value = (
        value.replace("⁺", "+").replace("⁻", "-")
        .replace("−", "-").replace("–", "-")
    )
    adducts = []
    for part in re.split(r"[,;|]", value):
        s = re.sub(r"\s+", "", part).strip("?.")
        s = re.sub(r"\d*[+-]$", "", s).strip("()[]")
        s = re.sub(r"(?<=[-+])H20(?=[-+]|$)", "H2O", s)
        s = re.sub(r"^M2(?=[+-])", "2M", s)
        s = re.sub(r"^m(?=[+-])", "M", s)
        if ADDUCT_RE.fullmatch(s) and s not in adducts:
            adducts.append(s)
    return ", ".join(adducts) or None


_FORMULA_TOKEN = re.compile(r"([A-Z][a-z]?)(\d*)")
_ADDUCT_ALIASES = {
    "FA": "CH2O2",
    "Hac": "C2H4O2",
    "HAc": "C2H4O2",
    "ACN": "C2H3N",
    "CH3CN": "C2H3N",
    "CH3OH": "CH4O",
    "CH3COO": "C2H3O2",
    "HCOO": "CHO2",
    "HCOOH": "CH2O2",
    "MeOH": "CH4O",
    "EtOH": "C2H6O",
}


@lru_cache(maxsize=None)
def _formula_mass(formula: str) -> float | None:
    """Monoisotopic mass of a neutral chemical formula."""
    formula = formula.replace(" ", "")
    if not formula:
        return None
    pt = Chem.GetPeriodicTable()
    symbol_to_number = {
        pt.GetElementSymbol(i): i for i in range(1, 119)
    }
    total = 0.0
    pos = 0
    for match in _FORMULA_TOKEN.finditer(formula):
        if match.start() != pos or not match.group(1):
            return None
        symbol, count = match.group(1), match.group(2)
        atomic_number = symbol_to_number.get(symbol)
        if not atomic_number:
            return None
        total += pt.GetMostCommonIsotopeMass(atomic_number) * (int(count) if count else 1)
        pos = match.end()
    if pos != len(formula) or total <= 0:
        return None
    return total


@lru_cache(maxsize=None)
def _adduct_candidates(value: str):
    """(M multiplier, mass delta, charge) of each adduct in a free-text cell."""
    value = (
        value.replace("⁺", "+").replace("⁻", "-")
        .replace("−", "-").replace("–", "-")
    )
    candidates = []
    for part in re.split(r"[,;|]", value):
        s = re.sub(r"\s+", "", part).strip("?.")
        if not s:
            continue
        charge = 1
        sign = 1
        m_charge = re.search(r"(\d*)([+-])$", s)
        if m_charge and re.search(r"[\]\)]", s[:m_charge.start()]):
            magnitude = int(m_charge.group(1)) if m_charge.group(1) else 1
            sign = 1 if m_charge.group(2) == "+" else -1
            charge = magnitude
            s = s[:m_charge.start()]
        s = s.strip("()[]")
        s = re.sub(r"(?<=[-+])H20(?=[-+]|$)", "H2O", s)
        m_mult = re.match(r"^(?:(\d+)M|M(\d*))", s)
        if not m_mult:
            continue
        multiplier = int(m_mult.group(1) or m_mult.group(2) or 1)
        rest = s[m_mult.end():]
        if rest and rest[0] not in "+-":
            continue
        if not m_charge:
            charge = 1 if "+" in rest else 1
            sign = -1 if ("-" in rest and "+" not in rest) else 1
        delta = 0.0
        pos = 0
        for term in re.finditer(r"([+-])(\d*)([A-Za-z0-9]+)", rest):
            if term.start() != pos:
                delta = None
                break
            t_sign = 1 if term.group(1) == "+" else -1
            coeff = int(term.group(2)) if term.group(2) else 1
            core = term.group(3)
            formula = _ADDUCT_ALIASES.get(core, core)
            mass = _formula_mass(formula)
            if mass is None:
                delta = None
                break
            delta += t_sign * coeff * mass
            pos = term.end()
        if delta is None or pos != len(rest):
            continue
        candidates.append((multiplier, delta, sign * charge))
    return tuple(candidates)


def _structure_exact_mass(inchi, smiles, formula=None) -> float | None:
    """Theoretical neutral monoisotopic mass from a structure or formula."""
    inchi, smiles = _clean(inchi), _clean(smiles)
    mol = None
    if inchi:
        mol = Chem.MolFromInchi(inchi if inchi.startswith("InChI=") else f"InChI={inchi}")
    if mol is None and smiles:
        mol = Chem.MolFromSmiles(smiles)
    if mol is not None:
        mass = Descriptors.ExactMolWt(mol)
        return float(mass) if mass and mass > 0 else None
    formula = _clean(formula)
    return _formula_mass(formula) if formula else None


def _fill_exact_mass_from_chebi(df: pd.DataFrame) -> None:
    """Fill missing exact_mass from the ChEBI structures of the ChEBI links."""
    if "exact_mass" not in df or "chebi" not in df:
        return
    missing = df["exact_mass"].isna() & df["chebi"].notna()
    if not missing.any():
        return
    smiles_map = _chebi_index().get("smiles", {})
    chebi_smiles = df.loc[missing, "chebi"].map(smiles_map)
    mass_by_smiles = {
        sm: _structure_exact_mass(None, sm)
        for sm in chebi_smiles.dropna().unique()
    }
    df.loc[missing, "exact_mass"] = chebi_smiles.map(mass_by_smiles)


def _mass_difference(observed_mz, neutral_mass, adduct_text) -> float | None:
    """Abs Da difference between observed m/z and the theoretical ion m/z."""
    if pd.isna(observed_mz) or pd.isna(neutral_mass) or not isinstance(adduct_text, str):
        return None
    candidates = _adduct_candidates(adduct_text.strip())
    if not candidates:
        return None
    errors = []
    for multiplier, delta, charge in candidates:
        if not charge:
            continue
        theoretical = (multiplier * float(neutral_mass) + delta) / abs(charge)
        errors.append(abs(float(observed_mz) - theoretical))
    return min(errors) if errors else None


def _structure_inchikey(inchikey, inchi, smiles) -> str | None:
    """The given InChIKey, else one computed by RDKit from the InChI or SMILES."""
    inchikey, inchi, smiles = _clean(inchikey), _clean(inchi), _clean(smiles)
    if inchikey and INCHIKEY_RE.fullmatch(inchikey):
        return inchikey
    # the INCHI column sometimes holds the InChIKey itself
    if inchi and INCHIKEY_RE.fullmatch(inchi):
        return inchi
    mol = None
    if inchi:
        mol = Chem.MolFromInchi(inchi if inchi.startswith("InChI=") else f"InChI={inchi}")
    if mol is None and smiles:
        mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    key = Chem.MolToInchiKey(mol)
    return key or None


def _cas_number(value) -> str | None:
    """A CAS number with its hyphens, checked against its check digit.

    GNPS libraries often store it without hyphens (73223 for 73-22-3).
    """
    value = _clean(value)
    if not value:
        return None
    m = CAS_RE.fullmatch(value)
    if m:
        body, check = m[1] + m[2], m[3]
    elif value.isdigit() and 5 <= len(value) <= 10:
        body, check = value[:-1], value[-1]
    else:
        return None
    total = sum(i * int(d) for i, d in enumerate(reversed(body), 1))
    if total % 10 != int(check):
        return None
    return f"{body[:-2]}-{body[-2:]}-{check}"


def _pubchem_cid(value) -> str | None:
    """GNPS's Pubmed_ID column holds PubChem CIDs, some written as floats."""
    value = _clean(value)
    if not value:
        return None
    value = value.removesuffix(".0")
    return value if value.isdigit() else None


def _candidate_names(value) -> list[str]:
    """Plain compound names in a GNPS Compound_Name, none for analog hits."""
    value = _clean(value)
    if not value or ANALOG_NAME_RE.search(value):
        return []
    if m := NIST_NAME_RE.match(value):
        value = m[1]
    value = value.rsplit("!", 1)[-1]  # NCGC00169591-02!<name>
    value = DB_PREFIX_RE.sub("", value)
    value = value.split(";")[0]  # "PC(17:1/0:0); [M+H]+ C25H51N1O7P1"
    value = re.sub(r"\s*\[[^\]]*\]\s*$", "", value)  # "[IIN-based: Match]"
    value = re.sub(r"\s+CollisionEnergy:\S+$", "", value)
    value = re.sub(r"\s+-\s+\d+(\.\d+)?\s*eV$", "", value)  # "THIAMINE - 20.0 eV"
    return [n for n in (_normalize_name(v) for v in value.split("|")) if n]


def _resolve_chebi(row, index: dict[str, dict]) -> tuple[int | None, str | None]:
    """ChEBI compound of one library hit and the route that found it."""
    key = _structure_inchikey(row["InChIKey"], row["INCHI"], row["Smiles"])
    if key and (hit := index["inchikey"].get(key)):
        return hit, "inchikey"
    name = row["Compound_Name"] if isinstance(row["Compound_Name"], str) else ""
    for m in CHEBI_ID_RE.finditer(name):
        if hit := index["primary"].get(int(m[1])):
            return hit, "chebi_id"
    if (cas := _cas_number(row["CAS_Number"])) and (hit := index["cas"].get(cas)):
        return hit, "cas"
    if (cid := _pubchem_cid(row["Pubmed_ID"])) and (hit := index["pubchem_cid"].get(cid)):
        return hit, "pubchem_cid"
    for n in _candidate_names(name):
        if hit := index["name"].get(n):
            return hit, "name"
    return None, None


CHEBI_INPUT_COLUMNS = ["InChIKey", "INCHI", "Smiles", "Compound_Name", "CAS_Number", "Pubmed_ID"]


def add_chebi_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Add ``chebi`` and ``chebi_match`` to a GNPS hits table.

    ``chebi`` holds the ChEBI number of the library compound, found by
    InChIKey, ChEBI ID in the name, CAS number, PubChem CID or name
    (CHEBI_ROUTES); ``chebi_match`` names the route. Each library spectrum is
    resolved once.
    """
    RDLogger.DisableLog("rdApp.*")
    index = _chebi_index()
    for col in CHEBI_INPUT_COLUMNS:
        if col not in df.columns:
            df[col] = None
    keyed = df[CHEBI_INPUT_COLUMNS].drop_duplicates()
    resolved = [_resolve_chebi(row, index) for row in keyed.to_dict("records")]
    keyed = keyed.assign(
        chebi=pd.array([r[0] for r in resolved], dtype="Int64"),
        chebi_match=[r[1] for r in resolved],
    )
    df = df.drop(columns=["chebi", "chebi_close", "chebi_match"], errors="ignore")
    return df.merge(keyed, on=CHEBI_INPUT_COLUMNS, how="left")


def add_chebi_columns_from(df: pd.DataFrame, columns: dict[str, str]) -> pd.DataFrame:
    """``add_chebi_columns`` on a table whose columns have other names.

    ``columns`` maps a resolver input (CHEBI_INPUT_COLUMNS) to the column of
    ``df`` holding it; inputs left out are empty. Note that ``Pubmed_ID`` is
    read as a PubChem CID, as in GNPS libraries.
    """
    keyed = pd.DataFrame(
        {c: df[columns[c]] if c in columns else None for c in CHEBI_INPUT_COLUMNS},
        index=df.index,
    ).astype(object).where(lambda x: x.notna(), None)
    resolved = add_chebi_columns(keyed.reset_index(drop=True))
    out = df.copy()
    for col in ("chebi", "chebi_match"):
        out[col] = resolved[col].array  # keeps chebi an Int64, not a float
    return out


def chebi_csv_source(root: Path = Path("mapping/csv_output/GNPS")) -> None:
    """Add the ChEBI columns to every gnps_data.csv already written."""
    files = sorted(root.glob("*/gnps_data.csv"))
    counts: dict[str, int] = {}
    for path in tqdm(files, desc="chebi", unit="file"):
        # keep_default_na: the other columns are written back untouched
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        df = add_chebi_columns(df.replace("", None))
        for route, n in df["chebi_match"].value_counts().items():
            counts[route] = counts.get(route, 0) + n
        df.to_csv(path, index=False)
    tqdm.write(f"ChEBI routes over {len(files)} files: {counts}")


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


# GNPS.ttl joined with the workflow mapping. One file per workflow, so that
# parallel runs mapping an MN and an FBMN job do not overwrite each other's.
FULL_GNPS_TEMPLATES = {"MN_GPNS.ttl": "FULL_GNPS_MN.ttl", "FBMN_GNPS.ttl": "FULL_GNPS_FBMN.ttl"}


def _write_full_gnps_mapping(merge_mapping: str, extra_template: str | None) -> str:
    name = FULL_GNPS_TEMPLATES.get(extra_template, "FULL_GNPS.ttl")
    if extra_template is not None:
        merge_mapping += Path(f"{MAPPING_FOLDER}{extra_template}").read_text()
    # written aside then renamed: a run reading it never sees a half-written file
    target = Path(f"{MAPPING_FOLDER}{name}")
    partial = target.with_name(f"{name}.{os.getpid()}.part")
    partial.write_text(merge_mapping)
    os.replace(partial, target)
    return name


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
    file: str, id_meta: Metadata, materialize_abundance: bool = False
) -> tuple[dict[str, pd.DataFrame | dict], str]:
    with open(f"{MAPPING_FOLDER}GNPS.ttl") as f:
        merge_mapping = f.read() + "\n"

    df = pd.read_csv(file, sep="\t", na_values=["", " ", "N/A"])

    # a job with no library hits still ships the annotation table, header only
    if df.empty:
        raise NothingToMap(f"No annotations in {file}")

    if "#Scan#" not in df.columns:
        raise ValueError(f"#Scan# column is required for {id_meta}")

    # a stray field shifts every later column of the row, which leaves the CAS
    # number under Charge: the name and scores of that row can't be trusted
    if "Charge" in df.columns:
        # some libraries write the charge with its sign after it ("1+", "2-",
        # GNPS2 job bf9e7840): a valid charge, made a signed integer for
        # xsd:integer, not a shifted row
        signed = df["Charge"].astype("string").str.strip().str.extract(r"^(\d+)([+-])$")
        is_signed = signed[0].notna()
        df.loc[is_signed, "Charge"] = (
            signed.loc[is_signed, 1].map({"+": 1, "-": -1}) * signed.loc[is_signed, 0].astype(int)
        )
        shifted = df["Charge"].notna() & pd.to_numeric(df["Charge"], errors="coerce").isna()
        if shifted.any():
            print(f"Dropping {shifted.sum()} shifted row(s) of {file}")
            df = df[~shifted].copy()

    task_id = _gnps_job_dir(id_meta.file).name
    _annotate_gnps_df(df, task_id)
    df = add_chebi_columns(df)
    gnps2 = _is_gnps2(_gnps_job_dir(id_meta.file))
    df["USI"] = [
        _gnps_spectrum_usi(task_id, int(scan), gnps2) for scan in df["#Scan#"]
    ]

    if id_meta.origin != "remote":
        return {"gnps_data": df}, _write_full_gnps_mapping(merge_mapping, None)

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
        # a few jobs were downloaded with an empty params.xml; it only gives
        # optional values (upload names, software, feature table)
        try:
            return ET.parse(job_folder / "params.xml").getroot()
        except (ET.ParseError, FileNotFoundError):
            tqdm.write(f"Unreadable params.xml for {id_meta}")
            return ET.Element("parameters")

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
        if materialize_abundance:
            return pd.read_csv(quantification_path)
        return pd.read_csv(
            quantification_path,
            usecols=["row ID", "row m/z", "row retention time"],
        )

    with ThreadPoolExecutor(max_workers=3) as ex:
        summary_future = ex.submit(_read_summary)
        params_future = ex.submit(_read_params)
        secondary_future = ex.submit(_read_secondary)
        summary_df = summary_future.result()
        params_root = params_future.result()
        secondary_df = secondary_future.result()

    summary_df["task_id"] = task_id
    # the cluster index is the scan of the clustered spectrum in the task MGF
    summary_df["USI"] = [
        _gnps_spectrum_usi(task_id, int(i), gnps2) for i in summary_df["cluster index"]
    ]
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
        cluster_df["#Filename"] = cluster_df["internal_filename"].map(file_map)

        template = _write_full_gnps_mapping(merge_mapping, "MN_GPNS.ttl")
        return {
            "gnps_data": df,
            "cluster_info": cluster_df,
            "cluster_summary": summary_df,
            "sources": build_sources_df(id_meta, df),
        }, template

    quant_el = params_root.find(".//parameter[@name='QUANT_TABLE_SOURCE']")
    software_name = quant_el.text if quant_el is not None else None
    summary_df["software"] = software_name

    if 'SumPeakIntensity' not in summary_df.columns:
        summary_df['SumPeakIntensity'] = summary_df['sum(precursor intensity)']

    ft = params_root.find(".//parameter[@name='quantification_table']")
    feature_table = ft.text[2:] if ft is not None and ft.text is not None else None

    id_cols = ["row ID", "row m/z", "row retention time"]
    abundance_df = secondary_df
    if abundance_df.empty:
        abundance_df = pd.DataFrame(columns=id_cols + ["mzml", "abundance"])
    elif materialize_abundance:
        cols = abundance_df.columns.to_series()
        keep_mask = (
            ~cols.isin(GNPS_NON_ABUNDANCE_COLS)
            & ~cols.str.match(r"^Unnamed:\s*\d+$")
        )
        abundance_df = abundance_df[id_cols + abundance_df.columns[keep_mask].tolist()]
        abundance_df.columns = abundance_df.columns.str.replace(
            r"\s*Peak (?:area|height)\s*$", "", regex=True
        ).str.strip()
        abundance_df = abundance_df.melt(
            id_vars=id_cols, var_name="mzml", value_name="abundance"
        )
        abundance_df["abundance"] = pd.to_numeric(abundance_df["abundance"], errors="raise")
        abundance_df = abundance_df[abundance_df["abundance"] > 0]
    else:
        # the features only: no sample column
        abundance_df = abundance_df[id_cols].drop_duplicates("row ID").copy()
        abundance_df["mzml"] = None
        abundance_df["abundance"] = None

    abundance_df["task_id"] = task_id
    abundance_df["software"] = software_name
    template = _write_full_gnps_mapping(merge_mapping, "FBMN_GNPS.ttl")
    return {
        "gnps_data": df,
        "fbmn_cluster_summary": summary_df,
        "fbmn_abundance": abundance_df,
        "sources": build_sources_df(id_meta, df, feature_table),
    }, template


# Columns of the MetaboLights MAF specification. MTBLS.ttl references them, so a
# file lacking one gets it empty (an absent column aborts the
# materialization). Every other column is a sample abundance column, apart
# from the curation columns MetaboLights appends.
MAF_COLUMNS = [
    "database_identifier",
    "chemical_formula",
    "smiles",
    "inchi",
    "metabolite_identification",
    "mass_to_charge",
    "fragmentation",
    "modifications",
    "charge",
    "retention_time",
    "taxid",
    "species",
    "database",
    "database_version",
    "reliability",
    "uri",
    "search_engine",
    "search_engine_score",
    "smallmolecule_abundance_sub",
    "smallmolecule_abundance_stdev_sub",
    "smallmolecule_abundance_std_error_sub",
]
MAF_IDENTIFICATION_COLUMNS = [
    "database_identifier",
    "chemical_formula",
    "smiles",
    "inchi",
    "metabolite_identification",
]
MAF_NON_SAMPLE_COLUMNS = re.compile(
    r"^(Unnamed:\s*\d+|assigned_\w+|\w+_identifier_search_\w+|standard error|No)$"
)


# papers citing MetaboLights / Metabolomics Workbench studies
MM_PAPERS_CSV = Path("data_retriever/MM_papers_summary.csv")
STUDY_PAPERS_COLUMNS = ["study_id", "pmid", "doi_url", "title", "authors", "license_url"]
_MM_PAPERS: "pd.DataFrame | None" = None
_PAPER_LICENSES: "dict[str, str] | None" = None


def _paper_licenses() -> dict[str, str]:
    """license_url of the papers in papers_summary.csv, keyed by pmid."""
    global _PAPER_LICENSES
    if _PAPER_LICENSES is None:
        if PAPERS_CSV.exists():
            summary = pd.read_csv(
                PAPERS_CSV, usecols=["pmid", "license_url"], dtype=str
            )
            _PAPER_LICENSES = dict(
                summary.dropna(subset=["license_url"]).itertuples(index=False)
            )
        else:
            _PAPER_LICENSES = {}
    return _PAPER_LICENSES


def _study_papers(study_id: str) -> pd.DataFrame:
    """Papers of one study: pmid, doi_url (paper IRI, as in
    spectrum_match.ttl), title, authors and license."""
    global _MM_PAPERS
    if _MM_PAPERS is None:
        if not MM_PAPERS_CSV.exists():
            _MM_PAPERS = pd.DataFrame(columns=STUDY_PAPERS_COLUMNS)
        else:
            columns = pd.read_csv(MM_PAPERS_CSV, nrows=0).columns
            usecols = ["pmid", "doi", "title", "authors", "studies"]
            if "license_url" in columns:
                usecols.append("license_url")
            papers = pd.read_csv(MM_PAPERS_CSV, usecols=usecols, dtype=str)
            papers["study_id"] = papers["studies"].str.split("|")
            papers = papers.explode("study_id")
            papers["study_id"] = papers["study_id"].str.strip()

            # license from the MetaboLights / Workbench summary when present,
            # else from the shared papers summary
            if "license_url" not in papers:
                papers["license_url"] = papers["pmid"].map(_paper_licenses())
            dois = papers["doi"].fillna("")
            papers["doi_url"] = ("https://doi.org/" + dois).where(dois != "")
            _MM_PAPERS = papers[STUDY_PAPERS_COLUMNS].drop_duplicates(
                ["study_id", "doi_url"]
            )
    return _MM_PAPERS[_MM_PAPERS["study_id"] == study_id]


_REPO_FILE_USIS: "RepoFileUsis | None" = None


def _repo_files() -> "RepoFileUsis":
    global _REPO_FILE_USIS
    if _REPO_FILE_USIS is None:
        _REPO_FILE_USIS = RepoFileUsis()
    return _REPO_FILE_USIS


def _repo_file_usi(study_id: str, path: str) -> str:
    """USI of a MetaboLights or Metabolomics Workbench data file.

    ``mzspec:<study>:<path in the study file tree>``, as Pan-ReDU builds it,
    so the file IRI is the one PanRedu.ttl gives the same file.
    """
    return _repo_files()(study_id, path)


def _add_usis(files: pd.DataFrame, study_id: str) -> pd.DataFrame:
    """USI column, and in_pan_redu: whether Pan-ReDU lists that same USI
    (the file node then merges with the Pan-ReDU one)."""
    files["USI"] = [_repo_file_usi(study_id, f) for f in files["filename"]]
    if _REPO_FILE_USIS is not None:
        files["in_pan_redu"] = files["USI"].isin(_REPO_FILE_USIS.redu.usis)
    else:  # no file: the resolver was never built
        files["in_pan_redu"] = pd.Series(dtype=bool)
    return files


FILES_COLUMNS = ["study_id", "sample", "filename", "USI", "in_pan_redu"]


# Repository licences. MetaboLights moved to CC0 for submissions from
# 2025-04-01; earlier submissions keep the EMBL-EBI Terms of Use. The
# investigation file's Comment[License] wins when it names a known licence.
LICENSE_CC0 = "https://creativecommons.org/publicdomain/zero/1.0/"
LICENSE_CC_BY_4_0 = "https://creativecommons.org/licenses/by/4.0/"
LICENSE_CC_BY_NC_ND_4_0 = "https://creativecommons.org/licenses/by-nc-nd/4.0/"
LICENSE_EMBL_EBI_TOU = "https://www.ebi.ac.uk/about/terms-of-use"
MTBLS_CC0_FROM = pd.Timestamp("2025-04-01")


def _read_investigation_fields(study_dir: Path) -> dict[str, str]:
    """Key/value pairs of the ISA-Tab investigation file (i_Investigation.txt)."""
    path = study_dir / "i_Investigation.txt"
    if not path.exists():
        return {}
    fields: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "\t" not in line:
            continue
        key, value = line.split("\t", 1)
        key, value = key.strip(), value.strip()
        if key and value and key not in fields:
            fields[key] = value
    return fields


def _iso_date(value: str | None) -> str | None:
    if not value:
        return None
    date = pd.to_datetime(value, errors="coerce")
    return date.strftime("%Y-%m-%d") if pd.notna(date) else None


def _mtbls_license(study_dir: Path) -> tuple[str, str, str | None]:
    """Licence IRI, provenance and submission date of a MetaboLights study."""
    fields = _read_investigation_fields(study_dir)
    explicit = (fields.get("Comment[License]") or "").strip()
    explicit_lower = explicit.lower()
    submitted = (
        fields.get("Investigation Submission Date")
        or fields.get("Study Submission Date")
        or fields.get("Investigation Public Release Date")
        or fields.get("Study Public Release Date")
    )
    submission_date = _iso_date(submitted)

    if explicit_lower:
        if "cc0" in explicit_lower or "creative commons zero" in explicit_lower:
            return LICENSE_CC0, "investigation", submission_date
        if "by-nc-nd" in explicit_lower:
            return LICENSE_CC_BY_NC_ND_4_0, "investigation", submission_date
        if "cc by 4" in explicit_lower or "attribution 4" in explicit_lower:
            return LICENSE_CC_BY_4_0, "investigation", submission_date
        # EMBL-EBI Terms of Use and unknown values fall through to the date rule
    if submission_date and pd.Timestamp(submission_date) >= MTBLS_CC0_FROM:
        return LICENSE_CC0, "submission-date", submission_date
    return (
        LICENSE_EMBL_EBI_TOU,
        "investigation" if explicit_lower else "fallback",
        submission_date,
    )


def _mw_license(mwtabfile) -> tuple[str, str]:
    """Licence of a Metabolomics Workbench analysis.

    Uses a licence field from the mwTab header when one is present (the REST
    API exposes it per study); otherwise the repository default, CC BY-NC-ND
    4.0, applies.
    """
    for section in ("METABOLOMICS WORKBENCH", "STUDY", "PROJECT"):
        values = mwtabfile.get(section, {}) or {}
        for key, value in values.items():
            if "licen" not in str(key).lower() or not value:
                continue
            text = str(value).lower()
            if "cc0" in text or "creative commons zero" in text:
                return LICENSE_CC0, "api"
            if "by-nc-nd" in text:
                return LICENSE_CC_BY_NC_ND_4_0, "api"
            if "cc by" in text or "attribution" in text:
                return LICENSE_CC_BY_4_0, "api"
    return LICENSE_CC_BY_NC_ND_4_0, "default"


def _mtbls_assay_files(maf_path: Path) -> pd.DataFrame:
    """Raw and derived files of the assays whose metabolites the MAF holds.

    The ISA assay file (a_*.txt) lists, per sample, its "MS Assay Name", its
    "Raw Spectral Data File" and "Derived Spectral Data File" columns, and the
    "Metabolite Assignment File" it was annotated in. A MAF sample column is
    named after the assay name or the sample name.
    """
    study_id = maf_path.parent.name
    frames = []
    for assay_path in maf_path.parent.glob("a_*.txt"):
        try:
            assay = pd.read_csv(assay_path, sep="\t", dtype=str, encoding="latin-1")
        except (pd.errors.ParserError, pd.errors.EmptyDataError):
            continue
        maf_cols = [c for c in assay.columns if c.startswith("Metabolite Assignment File")]
        if not maf_cols or not assay[maf_cols].eq(maf_path.name).any(axis=None):
            continue
        assay = assay[assay[maf_cols].eq(maf_path.name).any(axis=1)]
        file_cols = [
            c for c in assay.columns
            if c.startswith(("Raw Spectral Data File", "Derived Spectral Data File"))
        ]
        if not file_cols:  # e.g. NMR assays without spectral data file columns
            continue
        for name_col in ("MS Assay Name", "Sample Name"):
            if name_col not in assay.columns:
                continue
            long = assay.melt(id_vars=[name_col], value_vars=file_cols, value_name="filename")
            frames.append(long.rename(columns={name_col: "sample"})[["sample", "filename"]])
    if not frames:
        return pd.DataFrame(columns=FILES_COLUMNS)
    files = pd.concat(frames).dropna().drop_duplicates()
    files = files[files["filename"].astype(str).str.strip() != ""]
    files["study_id"] = study_id
    files = _add_usis(files, study_id)
    return files[FILES_COLUMNS].reset_index(drop=True)


def maf_to_dfs(
    maf_file: str, id_meta: Metadata, materialize_abundance: bool = False
) -> dict[str, pd.DataFrame | dict]:
    maf_path = Path(maf_file)
    for encoding in TEXT_ENCODINGS:
        try:
            df = pd.read_csv(maf_path, sep="\t", encoding=encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise NothingToMap(f"{maf_path} is not readable as text")
    if "metabolite_identification" not in df.columns:
        # a few studies ship a raw peak table (XCMS/CAMERA) under the m_ name
        raise NothingToMap(f"{maf_path} is not a metabolite assignment file")
    # SML_ID only counts rows within one MAF file, so on its own it makes row N
    # of every study collapse onto the same URIs once the KGs are merged.
    df["SML_ID"] = pd.Series(range(1, len(df) + 1))
    df["study_id"] = maf_path.parent.name
    df["maf_file"] = maf_path.stem
    df["annotation_file"] = str(maf_file)
    license_url, license_source, submission_date = _mtbls_license(maf_path.parent)
    df["license_url"] = license_url
    df["license_source"] = license_source
    df["submission_date"] = submission_date

    sample_cols = [
        c
        for c in df.columns
        if c not in MAF_COLUMNS
        and c not in (
            "SML_ID", "study_id", "maf_file", "annotation_file",
            "license_url", "license_source", "submission_date",
        )
        and not MAF_NON_SAMPLE_COLUMNS.match(str(c))
    ]
    for col in MAF_COLUMNS:
        if col not in df.columns:
            df[col] = None

    # About a quarter of MAF lines are features nothing was assigned to. MTBLS.ttl
    # keys the annotation on this column, so those lines give a feature only.
    identified = (
        df[MAF_IDENTIFICATION_COLUMNS]
        .apply(lambda s: s.astype("string").str.strip())
        .replace("", pd.NA)
        .notna()
        .any(axis=1)
    )
    df["annotation_key"] = (
        df["study_id"] + "_" + df["maf_file"] + "_" + df["SML_ID"].astype(str)
    ).where(identified)

    # InChIKey computed by RDKit from the MAF's InChI, or from its SMILES where
    # the InChI is absent or unreadable (MAFs give no InChIKey)
    RDLogger.DisableLog("rdApp.*")
    structures = (
        df[["inchi", "smiles"]].astype("string").where(df["annotation_key"].notna())
    )
    keys = {
        (i, s): _structure_inchikey(None, i, s)
        for i, s in structures.dropna(how="all").drop_duplicates().itertuples(index=False)
    }
    df["inchikey"] = [keys.get(pair) for pair in structures.itertuples(index=False)]

    # The ChEBI ID is the MAF's own database_identifier ("CHEBI:15422"), taken
    # as is; lines citing another database (HMDB, ...) or none get the ChEBI
    # entry of their structure (by that InChIKey), else the one named as
    # their metabolite_identification. chebi_match names the route.
    index = _chebi_index()
    own = pd.to_numeric(
        df["database_identifier"].astype("string").str.extract(r"CHEBI:(\d+)", flags=re.I)[0],
        errors="coerce",
    ).astype("Int64")
    by_structure = df["inchikey"].map(index["inchikey"]).astype("Int64")
    names = df["metabolite_identification"].where(own.isna() & by_structure.isna())
    named = {
        n: next((hit for c in _candidate_names(n) if (hit := index["name"].get(c))), None)
        for n in names.dropna().unique()
    }
    by_name = names.map(named).astype("Int64")
    df["chebi"] = own.fillna(by_structure).fillna(by_name)
    df["chebi_match"] = pd.Series(None, index=df.index, dtype="string")
    for route, found in (("name", by_name), ("inchikey", by_structure), ("chebi_id", own)):
        df["chebi_match"] = df["chebi_match"].mask(found.notna(), route)
    # unidentified lines carry no ChEBI node
    for col in ("chebi", "chebi_match"):
        df[col] = df[col].where(df["annotation_key"].notna())
    # normalized adduct ion from the MAF modifications column
    df["adduct"] = (
        df["modifications"].map(_normalize_adduct)
        .where(df["annotation_key"].notna())
    )
    structures = df[["inchi", "smiles", "chemical_formula"]].astype("string").where(
        df["annotation_key"].notna()
    )
    masses = {
        (i, s, f): _structure_exact_mass(None, i, s, f)
        for i, s, f in structures.dropna(how="all").drop_duplicates().itertuples(index=False)
    }
    df["exact_mass"] = [
        masses.get(triple) for triple in structures.itertuples(index=False)
    ]
    _fill_exact_mass_from_chebi(df)

    # Only MAFs giving abundances in sample columns that the assay ties to a
    # data file are mapped: there a metabolite links to the files it was
    # measured in. Many MAFs leave those columns empty (MTBLS13911) or name
    # samples the assay does not list.
    files_df = _mtbls_assay_files(maf_path).assign(maf_file=maf_path.stem)
    linked_samples = set(files_df["sample"])
    sample_cols = [
        c for c in sample_cols
        if c in linked_samples and pd.to_numeric(df[c], errors="coerce").notna().any()
    ]
    if not sample_cols:
        raise NothingToMap(f"{maf_path} has no abundance linked to a data file")

    # The value is only read for its presence (feature measured in the
    # sample): a line with no non-zero value in a linked sample is no
    # feature, and gives no node at all.
    measured = df[["SML_ID", *sample_cols]].melt(
        id_vars="SML_ID", var_name="sample", value_name="abundance"
    )
    value = pd.to_numeric(measured["abundance"], errors="coerce")
    measured = measured[value.notna() & (value != 0)].drop(columns="abundance")
    df = df[df["SML_ID"].isin(measured["SML_ID"])]
    if df.empty:
        raise NothingToMap(f"{maf_path} has no non-zero abundance in a linked sample")

    # annotation -> raw file pairs, resolved here through the sample so that
    # MTBLS.ttl maps them without a join on the abundance table
    annotation_files = (
        measured.merge(df[["SML_ID", "study_id", "maf_file", "annotation_key"]], on="SML_ID")
        .dropna(subset=["annotation_key"])
        .merge(files_df[["sample", "USI"]].dropna(), on="sample")
        [["study_id", "maf_file", "SML_ID", "annotation_key", "USI"]]
        .drop_duplicates(["annotation_key", "USI"])
    )

    # MTBLS.ttl types these as numbers; MAFs hold free text there at times
    # (MTBLS5219 puts the ion mode, "negative", in charge)
    for col in ("mass_to_charge", "retention_time"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    charge = pd.to_numeric(df["charge"], errors="coerce")
    df["charge"] = charge.where(charge == charge.round()).astype("Int64")
    df["mass_diff"] = None
    mass_mask = (
        df["mass_to_charge"].notna()
        & df["exact_mass"].notna()
        & df["modifications"].astype("string").str.strip().ne("").fillna(False)
    )
    if mass_mask.any():
        df.loc[mass_mask, "mass_diff"] = [
            _mass_difference(mz, mass, mods)
            for mz, mass, mods in df.loc[
                mass_mask, ["mass_to_charge", "exact_mass", "modifications"]
            ].itertuples(index=False)
        ]

    return {
        "mtbls_data": df[
            [
                *MAF_COLUMNS, "SML_ID", "study_id", "maf_file", "annotation_file",
                "annotation_key", "adduct", "exact_mass", "mass_diff",
                "inchikey", "chebi", "chebi_match",
                "license_url", "license_source", "submission_date",
            ]
        ],
        "mtbls_annotation_files": annotation_files,
        "mtbls_files": files_df,
        "mtbls_papers": _study_papers(maf_path.parent.name),
    }


# Metabolite columns MW.ttl references. Studies routinely ship only a subset,
# and a reference to a column that is absent aborts the materialization.
MW_METABOLITE_COLUMNS = [
    "moverz_quant",
    "ri",
    "ri_type",
    "retention_time",
    "pubchem_id",
    "inchi_key",
    "kegg_id",
    "other_id",
    "other_id_type",
    "adduct",
]


# SMILES, InChI and InChIKey of the PubChem CIDs MW studies give, and of the
# InChIKeys of the metabolites they give no CID for, fetched once from PUG
# REST and kept here (one cache per identifier kind)
PUBCHEM_PROPERTY_URL = (
    "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/{by}/property/SMILES,InChI,InChIKey/CSV"
)
PUBCHEM_PROPERTY_COLUMNS = ["CID", "SMILES", "InChI", "InChIKey"]
# identifier kind (PUG REST namespace) -> its cache and the column holding it
PUBCHEM_CACHES = {
    "cid": (Path("data_retriever/pubchem/cid_properties.csv"), "CID"),
    "inchikey": (Path("data_retriever/pubchem/inchikey_properties.csv"), "InChIKey"),
}
_PUBCHEM_PROPERTIES: dict[str, pd.DataFrame] = {}


def _read_pubchem_cache(by: str) -> pd.DataFrame:
    path, key = PUBCHEM_CACHES[by]
    cached = (
        pd.read_csv(path, dtype=str)
        if path.exists()
        else pd.DataFrame(columns=PUBCHEM_PROPERTY_COLUMNS, dtype=str)
    )
    return cached.drop_duplicates(key).set_index(key)


def pubchem_properties(ids, by: str = "cid", batch: int = 200) -> pd.DataFrame:
    """SMILES, InChI and InChIKey of PubChem compounds, indexed by the
    identifier they are asked by (str): the CID, or the InChIKey (by="inchikey").

    Identifiers the cache lacks are fetched in batches and appended to it
    under a lock, so parallel shards share it. One PubChem does not know is
    kept with empty properties, so that it is not asked again. An InChIKey
    shared by several CIDs takes the properties of the lowest one.
    """
    import fcntl

    path, key = PUBCHEM_CACHES[by]
    cols = PUBCHEM_PROPERTY_COLUMNS
    if by not in _PUBCHEM_PROPERTIES:
        _PUBCHEM_PROPERTIES[by] = _read_pubchem_cache(by)
    if by == "cid":
        # PubChem rejects the whole batch for one ID out of its range
        ids = {c for c in ids if 0 < int(c) < 2**31}
        missing = sorted(ids - set(_PUBCHEM_PROPERTIES[by].index), key=int)
    else:
        missing = sorted(set(ids) - set(_PUBCHEM_PROPERTIES[by].index))
    if missing:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path.with_suffix(".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if path.exists():  # another shard may have fetched them
                _PUBCHEM_PROPERTIES[by] = _read_pubchem_cache(by)
                missing = [c for c in missing if c not in _PUBCHEM_PROPERTIES[by].index]
            frames = []
            chunks = [missing[i:i + batch] for i in range(0, len(missing), batch)]
            while chunks:
                chunk = chunks.pop(0)
                try:
                    r = requests.post(
                        PUBCHEM_PROPERTY_URL.format(by=by),
                        data={by: ",".join(chunk)}, timeout=120,
                    )
                except requests.RequestException:
                    continue  # asked again next time
                if r.status_code == 400 and len(chunk) > 1:  # one bad ID: ask one by one
                    chunks[:0] = [[c] for c in chunk]
                    continue
                if r.status_code in (400, 404):  # not known to PubChem
                    got = pd.DataFrame(columns=cols, dtype=str)
                elif r.ok:
                    got = pd.read_csv(io.StringIO(r.text), dtype=str)
                    got = got.reindex(columns=cols)
                    got = got.sort_values("CID", key=lambda c: c.astype(int)).drop_duplicates(key)
                else:
                    continue
                unknown = sorted(set(chunk) - set(got[key]))
                frames.append(pd.concat([got, pd.DataFrame({key: unknown})], ignore_index=True))
                time.sleep(0.25)  # PubChem asks for at most 5 requests a second
            if frames:
                new = pd.concat(frames, ignore_index=True)[cols]
                new.to_csv(path, mode="a", index=False, header=not path.exists())
                _PUBCHEM_PROPERTIES[by] = pd.concat(
                    [_PUBCHEM_PROPERTIES[by], new.drop_duplicates(key).set_index(key)]
                )
    return _PUBCHEM_PROPERTIES[by]


def _add_pubchem_structures(metabolites: pd.DataFrame) -> pd.DataFrame:
    """pubchem_cid (the cleaned pubchem_id), and the SMILES, InChI and
    InChIKey PubChem gives for it. The study's own InChIKey is kept; PubChem's
    fills it where the study gives none. A metabolite with an InChIKey but no
    CID gets the SMILES and InChI PubChem gives for that InChIKey;
    structure_cid is the CID the structure comes from, either way."""
    metabolites["pubchem_cid"] = metabolites["pubchem_id"].map(_pubchem_cid)
    cids = metabolites["pubchem_cid"].dropna().unique()
    props = pubchem_properties(cids) if len(cids) else pd.DataFrame(
        columns=["SMILES", "InChI", "InChIKey"]
    )
    cid = metabolites["pubchem_cid"]
    metabolites["smiles"] = cid.map(props["SMILES"])
    metabolites["inchi"] = cid.map(props["InChI"])
    given = metabolites["inchi_key"].map(_clean)
    given = given.where(given.map(lambda k: bool(k) and bool(INCHIKEY_RE.fullmatch(k))))
    metabolites["inchi_key"] = given.fillna(cid.map(props["InChIKey"]))
    # no structure through the CID: ask PubChem by the InChIKey
    key = metabolites["inchi_key"].where(metabolites["smiles"].isna())
    keys = key.dropna().unique()
    metabolites["structure_cid"] = cid
    if len(keys):
        by_key = pubchem_properties(keys, by="inchikey")
        metabolites["smiles"] = metabolites["smiles"].fillna(key.map(by_key["SMILES"]))
        metabolites["inchi"] = metabolites["inchi"].fillna(key.map(by_key["InChI"]))
        metabolites["structure_cid"] = cid.fillna(key.map(by_key["CID"]))
    return metabolites


def _iter_mwtab_documents(mw_file: Path):
    """Yield every analysis contained in a Metabolomics Workbench export.

    A study with several analyses is downloaded as concatenated JSON documents
    inside a single file. ``mwtab.read_files`` rejects those with "Unknown file
    format", and even where it succeeds taking the first item silently drops
    every analysis but one, so decode the documents one by one.
    """
    text = mw_file.read_text()
    # strict=False: some exports carry raw control characters inside strings
    decoder = json.JSONDecoder(strict=False)
    idx = 0
    found = False
    while idx < len(text):
        try:
            doc, end = decoder.raw_decode(text, idx)
        except ValueError:
            break
        # newer exports wrap the analyses in a JSON array instead of
        # concatenating them
        for analysis in doc if isinstance(doc, list) else [doc]:
            # some exports pad the data sections with `false` placeholders,
            # which mwtab rejects (its force=True drops the wrong indexes)
            for key, section in analysis.items():
                if "METABOLITE_DATA" in key or "BINNED_DATA" in key:
                    for name in ("Data", "Metabolites", "Extended"):
                        if isinstance(section.get(name), list):
                            section[name] = [r for r in section[name] if isinstance(r, dict)]
            mwtabfile = mwtab.mwtab.MWTabFile(str(mw_file))
            mwtabfile.read_from_str(json.dumps(analysis))
            found = True
            yield mwtabfile
        idx = end
        while idx < len(text) and text[idx].isspace():
            idx += 1

    if not found:
        # not JSON at all: fall back to the plain mwTab reader
        try:
            yield from mwtab.read_files([str(mw_file)])
        except TypeError as exc:  # e.g. a truncated download
            raise NothingToMap(f"{mw_file}: {exc}") from exc


class NothingToMap(Exception):
    """The source file holds no annotation table to map."""


# Submitters name the mwTab metabolite columns freely ("KEGG ID", "kegg_id",
# "KEGG", "PubChem CID", "InChIKey", "Quantified m/z", ...). Keys are the
# names lowercased with separators collapsed to one space (_mw_column_key);
# the first alias found in a table wins. Precursor/product/calculated m/z
# are other quantities and stay unmapped.
MW_COLUMN_ALIASES = {
    "Metabolite": ["metabolite", "metabolite name"],
    "pubchem_id": ["pubchem id", "pubchem cid", "pubchem", "pubchemid", "pubchem code"],
    "inchi_key": ["inchi key", "inchikey"],
    "kegg_id": ["kegg id", "kegg", "keggid", "kegg compound id", "kegg code"],
    "moverz_quant": [
        "moverz quant", "quantified m z", "quantitated m z", "quant mz", "m z",
        "mz", "average mz", "m z meas", "medmz", "mass m z", "m z ratio",
    ],
    "ri": ["ri", "retention index"],
    "ri_type": ["ri type"],
    "retention_time": [
        "retention time", "retention time min", "retention time [min]",
        "retention_time", "retention_time_min", "retention time, min",
        "rt", "rt min", "rt(min)", "rt [min]", "rt_min", "rt minute",
        "ret time", "retention times", "medrt", "med rt", "average rt(min)",
        "average rt min", "mean retention time", "median retention time",
        "base rt", "baseRt".lower(), "time",
    ],
    "other_id": ["other id"],
    "other_id_type": ["other id type"],
    "adduct": [
        "adduct", "adducts", "adduct type", "adduct ion", "adduct ion name",
        "adduct name", "adduction", "adductname", "lib adduct",
    ],
}


def _mw_column_key(name) -> str:
    return re.sub(r"[\s_\-/()#.]+", " ", str(name).lower()).strip()


def _normalize_mw_table(df: pd.DataFrame) -> pd.DataFrame:
    """Rename the free-form mwTab metabolite columns to MW_COLUMN_ALIASES."""
    keys = {}
    for col in df.columns:
        keys.setdefault(_mw_column_key(col), col)
    renames = {}
    for target, aliases in MW_COLUMN_ALIASES.items():
        if target in df.columns:
            continue
        source = next((keys[a] for a in aliases if a in keys), None)
        if source is not None and source not in renames and source not in MW_COLUMN_ALIASES:
            renames[source] = target
    return df.rename(columns=renames)


def _split_raw_file_names(raw: str) -> list[str]:
    """The raw files of one RAW_FILE_NAME entry.

    Several files of a sample (polarities, columns) are listed separated by
    commas, semicolons or spaces. A space-separated entry is split only when
    every part is a data file (or when the parts repeat), since file names
    can hold spaces themselves.
    """
    names = [n.strip() for n in re.split(r"[,;]", raw) if n.strip()]
    out = []
    for name in names:
        tokens = name.split()
        if len(tokens) > 1 and (
            all(_strip_ext(t) != t.lower() for t in tokens) or len(set(tokens)) == 1
        ):
            out.extend(dict.fromkeys(tokens))
        else:
            out.append(name)
    return list(dict.fromkeys(out))


# a SUBJECT_SAMPLE_FACTORS column naming raw files besides RAW_FILE_NAME:
# RAW_FILE_NAME(C8-POS), RAW_FILE_NAME_1, raw_file, Raw files, RPN_Filename
_RAW_FILE_KEY = re.compile(r"raw.?files?|file.?names?|raw.?data|raw.?source", re.IGNORECASE)


def _mw_sample_files(
    mwtabfile, study_id: str, analysis_id: str, ion_mode: str | None = None
) -> pd.DataFrame:
    """Raw files of each sample, from SUBJECT_SAMPLE_FACTORS.

    RAW_FILE_NAME names them; newer studies label it (RAW_FILE_NAME(Raw
    file name), RAW_FILE_NAME(C18-NEG)) or use another column (raw_file,
    Raw files). A value of those other columns is kept only when it is a
    file of the study tree (without a tree, a file Pan-ReDU lists), and a column whose label carries the other
    polarity than the analysis is skipped. A sample no column links to a
    file Pan-ReDU lists is also linked to the file of the tree its Sample ID
    names, if any (S01 for Neg/S01.mzML).
    """
    factors = mwtabfile.get("SUBJECT_SAMPLE_FACTORS", []) or []
    repo = _repo_files()
    tree = repo._tree(study_id)
    mode = (ion_mode or "").strip().lower()[:3]
    chrom = mwtabfile.get("CHROMATOGRAPHY") or {}
    chromatography = tuple(
        str(chrom.get(k) or "") for k in ("COLUMN_NAME", "CHROMATOGRAPHY_TYPE")
    )
    rows = []
    for factor in factors:
        sample = str(factor.get("Sample ID") or "").strip()
        if not sample:
            continue
        for key, raw in (factor.get("Additional sample data") or {}).items():
            exact = key.strip() == "RAW_FILE_NAME"
            if not (exact or _RAW_FILE_KEY.search(key)):
                continue
            if not isinstance(raw, str) or raw.strip() in ("", "-"):
                continue
            polarity = repo._polarity(key)
            if not exact and polarity and mode in ("pos", "neg") and polarity != mode:
                continue
            # a single file name may hold commas or spaces itself
            names = [raw] if repo._resolve(study_id, raw.strip()) else _split_raw_file_names(raw)
            rows.extend(
                (sample, path)
                for name in names
                for path in repo.expand(study_id, name, ion_mode, chromatography)
                if exact or (path in tree["paths"] if tree else repo(study_id, path) in repo.redu.usis)
            )
    # Sample ID = file name, for the samples no column links to a file
    # Pan-ReDU lists: none at all, or a multi-sample .wiff whose per-sample
    # mzML Pan-ReDU lists (ST004487)
    if tree:
        listed = {
            sample for sample, path in rows
            if repo(study_id, path) in repo.redu.usis
        }
        for factor in factors:
            sample = str(factor.get("Sample ID") or "").strip()
            if sample and sample not in listed:
                rows.extend(
                    (sample, path)
                    for path in repo.expand(study_id, sample, ion_mode, chromatography)
                    if path in tree["paths"]
                )
    files = pd.DataFrame(rows, columns=["sample", "filename"]).drop_duplicates()
    files["study_id"] = study_id
    files["analysis_id"] = analysis_id
    files = _add_usis(files, study_id)
    return files[[*FILES_COLUMNS, "analysis_id"]]


def mw_to_dfs(
    mw_file: str, id_meta: Metadata, materialize_abundance: bool = False
) -> dict[str, pd.DataFrame | dict]:
    metabolite_frames: list[pd.DataFrame] = []
    data_frames: list[pd.DataFrame] = []
    file_frames: list[pd.DataFrame] = []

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
        license_url, license_source = _mw_license(mwtabfile)
        metabolites["license_url"] = license_url
        metabolites["license_source"] = license_source
        # MW.ttl maps it through pan_mapping, which only knows POSITIVE and
        # NEGATIVE; UNSPECIFIED and "POSITIVE and NEGATIVE" stay unmapped
        ion_mode = str(acquisition.get("ION_MODE", "")).strip().upper()
        metabolites["ion_mode"] = (
            ion_mode.capitalize() if ion_mode in ("POSITIVE", "NEGATIVE") else None
        )
        metabolites["annotation_file"] = str(mw_file)
        metabolite_frames.append(metabolites)
        files = _mw_sample_files(mwtabfile, study_id, analysis_id, ion_mode)
        file_frames.append(files)

        # The value is only read for its presence (metabolite measured in
        # the sample), in the samples tied to a data file: a metabolite with
        # no non-zero value there is no feature, and gives no node at all. A
        # Data row naming no metabolite of the Metabolites table is ignored.
        data = _normalize_mw_table(mwtabfile.get_table_as_pandas("Data"))
        sample_cols = [c for c in data.columns if c in set(files["sample"])]
        if data.empty or "Metabolite" not in data.columns or not sample_cols:
            metabolite_frames.pop()
            continue
        data = data[data["Metabolite"].isin(metabolites["Metabolite"])]
        measured = data.melt(
            id_vars=["Metabolite"],
            value_vars=sample_cols,
            var_name="sample",
            value_name="abundance",
        )
        value = pd.to_numeric(measured["abundance"], errors="coerce")
        measured = measured[value.notna() & (value != 0)].drop(columns="abundance")
        metabolite_frames[-1] = metabolites[metabolites["Metabolite"].isin(measured["Metabolite"])].copy()
        if metabolite_frames[-1].empty:
            metabolite_frames.pop()
            continue
        # metabolite -> raw file pairs, resolved here through the sample so
        # that MW.ttl maps them without a join on the abundance table
        pairs = measured.merge(files[["sample", "USI"]].dropna(), on="sample")
        pairs = pairs[["Metabolite", "USI"]].drop_duplicates()
        pairs["study_id"] = study_id
        pairs["analysis_id"] = analysis_id
        data_frames.append(pairs)

    if not metabolite_frames:
        # raw-data-only studies carry no MS_METABOLITE_DATA/NMR_* section;
        # others give no non-zero value in a sample tied to a data file
        raise NothingToMap(f"No measured metabolite with a data file for {id_meta}")

    mw_annotation_files = (
        pd.concat(data_frames, ignore_index=True)
        if data_frames
        else pd.DataFrame(columns=["Metabolite", "USI", "study_id", "analysis_id"])
    )

    metabolites = pd.concat(metabolite_frames, ignore_index=True)
    metabolites = _add_pubchem_structures(metabolites)
    metabolites = add_chebi_columns_from(
        metabolites,
        # the study's CID, else the one PubChem gives for its InChIKey
        {"InChIKey": "inchi_key", "Compound_Name": "Metabolite", "Pubmed_ID": "structure_cid"},
    ).drop(columns="structure_cid")
    # MW.ttl types these as numbers; the mwTab tables hold free text there at times
    for col in ("moverz_quant", "ri", "retention_time"):
        if col in metabolites:
            metabolites[col] = pd.to_numeric(metabolites[col], errors="coerce")
    pairs = metabolites[["inchi", "smiles"]].drop_duplicates()
    mass_map = {
        (i, s): _structure_exact_mass(None, i, s)
        for i, s in pairs.itertuples(index=False)
    }
    metabolites["exact_mass"] = [
        mass_map.get(pair) for pair in metabolites[["inchi", "smiles"]].itertuples(index=False)
    ]
    _fill_exact_mass_from_chebi(metabolites)
    raw_adducts = metabolites["adduct"].copy()
    metabolites["mass_diff"] = None
    mass_mask = (
        metabolites["moverz_quant"].notna()
        & metabolites["exact_mass"].notna()
        & raw_adducts.astype("string").str.strip().ne("").fillna(False)
    )
    if mass_mask.any():
        metabolites.loc[mass_mask, "mass_diff"] = [
            _mass_difference(mz, mass, add)
            for mz, mass, add in zip(
                metabolites.loc[mass_mask, "moverz_quant"],
                metabolites.loc[mass_mask, "exact_mass"],
                raw_adducts[mass_mask],
            )
        ]
    metabolites["adduct"] = raw_adducts.map(_normalize_adduct)
    return {
        "mw_metabolites": metabolites,
        "mw_annotation_files": mw_annotation_files,
        "mw_files": pd.concat(file_frames, ignore_index=True),
        "mw_papers": pd.concat(
            [_study_papers(s) for s in metabolites["study_id"].unique()],
            ignore_index=True,
        ),
    }


def _write_tables(dfs: dict[str, pd.DataFrame | dict], folder: Path) -> None:
    """Write each table as <name>.csv (or <name>.json) in an emptied folder."""
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    for var, df in dfs.items():
        if isinstance(df, dict):
            with open(folder / f"{var}.json", "w") as fp:
                json.dump(df, fp, indent=2)
        else:
            df.to_csv(folder / f"{var}.csv", index=False)


def mapping_create_and_run(
    kg_path: Path,
    template: str,
    source_dir: Path,
    file_id: str | None = None,
):
    """Map the tables in ``source_dir`` with ``template`` into ``kg_path``.

    The templates read "mapping/tmp/<table>.csv"; a copy of the template with
    those sources pointing to ``source_dir`` is written there and mapped, so
    that each file is mapped from its own folder and runs can go in parallel.
    """
    if kg_path.exists():
        os.remove(kg_path)

    text = Path(f"{MAPPING_FOLDER}{template}").read_text()
    mappings = source_dir / template
    mappings.write_text(text.replace('"mapping/tmp/', f'"{source_dir}/'))

    config = f"""
    [CONFIGURATION]
    # INPUT
    na_values=#N/A,N/A,#N/A N/A,n/a,NA,<NA>,#NA,NULL,null,NaN,nan,None,nul,missing value,not specified,,
    {"number_of_processes=" + os.environ["METABOKG_MORPH_PROCESSES"] if "METABOKG_MORPH_PROCESSES" in os.environ else "# number_of_processes=8"}

    # LOGS
    logging_level={LOGS_LEVEL}
    logs_file=

    udfs=utils/udf.py

    [DataSource]
    mappings: {mappings}
    """
    _set_stage(file_id, "materializing")
    # N-Triples lines straight from morph-kgc: no rdflib graph, no Turtle
    # serializer (which took ~75% of the time of a MetaboLights file)
    triples = morph_kgc.materialize_set(config)

    _set_stage(file_id, "serializing")
    # written aside then renamed: an interrupted run leaves no truncated graph
    # that the next run would take as done
    partial = kg_path.with_name(kg_path.name + ".part")
    with gzip.open(partial, "wt", encoding="utf-8", compresslevel=5) as out:
        for triple in triples:
            out.write(triple)
            out.write(" .\n")
    os.replace(partial, kg_path)


def router(file, id_meta: Metadata, materialize_abundance: bool = False):
    repo = id_meta.repo
    if repo == "GNPS":
        return gnps_to_dfs(file, id_meta, materialize_abundance)
    elif repo == "REDU":
        return pan_redu_to_dfs(file, id_meta), "PanRedu.ttl"
    elif repo == "MW":
        return mw_to_dfs(file, id_meta, materialize_abundance), "MW.ttl"
    elif repo == "MTBLS":
        return maf_to_dfs(file, id_meta, materialize_abundance), "MTBLS.ttl"
    else:
        tqdm.write(f"Unsupported file format: {file}")
        sys.exit(1)


def process_file(
    file: Path,
    id_meta: Metadata,
    materialize: bool = True,
    save: bool = True,
    rewrite: bool = False,
    materialize_abundance: bool = False,
) -> None:
    kg_name = f"{id_meta.id}.nt.gz"
    kg_path = Path(f"mapping/kg/{kg_name}")
    # graphs written before the switch to N-Triples
    legacy_kg_path = Path(f"mapping/kg/{id_meta.id}.ttl")
    csv_folder = Path(f"mapping/csv_output/{id_meta.repo}/{id_meta.id}")

    if (
        "38123557" in str(_gnps_job_dir(id_meta.file).parent)
    ):  # Open access repository-scale propagated nearest neighbor suspect spectral library for untargeted metabolomics
        kg_name = f"{id_meta.id}_GNPS.ttl"
    done = (kg_path.exists() or legacy_kg_path.exists()) if materialize else csv_folder.exists()
    if done and not rewrite:
        return
    if materialize and legacy_kg_path.exists():
        legacy_kg_path.unlink()

    _set_stage(id_meta.id, "preprocessing")
    try:
        dfs, template = router(file, id_meta, materialize_abundance)
    except (NothingToMap, pd.errors.ParserError) as exc:
        # ParserError: a malformed table, e.g. MTBLS12457's MAF has more
        # fields on its data rows than in its header
        tqdm.write(f"Skipping {id_meta}: {exc}")
        # a rewrite must not leave the graph of an earlier mapping behind
        if rewrite:
            kg_path.unlink(missing_ok=True)
            shutil.rmtree(csv_folder, ignore_errors=True)
        return
    # the mapping reads the saved tables, so materializing implies saving
    if save or materialize:
        _set_stage(id_meta.id, "saving")
        _write_tables(dfs, csv_folder)
    del dfs
    if materialize:
        mapping_create_and_run(kg_path, template, csv_folder, file_id=id_meta.id)


def iterate_local_sources(
    materialize: bool = True,
    save: bool = True,
    rewrite: bool = False,
    origin: str = "remote",
    materialize_abundance: bool = False,
    shard: tuple[int, int] = (0, 1),
    repos: tuple[str, ...] = ("GNPS", "MTBLS", "MW"),
):
    processed_files: list[str] = []

    repositories = [
        # {"repo": "GNPS", "root": GNPS_JOBS_DIR, "pattern": "*/*/*.tsv"},
        # Molecular networking jobs were re-downloaded to also get the raw
        # .mgf spectra; the annotation results table now lives under
        # result_specnets_DB/ instead of directly in the job folder.
        {"repo": "GNPS", "root": GNPS_JOBS_DIR, "pattern": "*/*/result_specnets_DB/*.tsv"},
        {"repo": "GNPS", "root": GNPS_JOBS_DIR, "pattern": "*/*/FEATURE-BASED*.tsv"},
        # METABOLOMICS-SNETS-MZMINE: the MZmine feature networking that
        # preceded FBMN. Same annotation table and clusterinfo_summary as FBMN
        # (it takes the FBMN mapping), but no quantification table.
        {"repo": "GNPS", "root": GNPS_JOBS_DIR, "pattern": "*/*/METABOLOMICS-SNETS-MZMINE*view_all_annotations_DB*.tsv"},
        {"repo": "MTBLS", "root": MTBLS_DIR, "pattern": "*/*maf.tsv"},
        {"repo": "MW", "root": MW_DIR, "pattern": "*/*.json"},
    ]

    tasks: list[tuple[str, Path]] = []
    for repo_info in repositories:
        repo_name = repo_info["repo"]
        if repo_name not in repos:
            continue
        for file_path in repo_info["root"].glob(repo_info["pattern"]):
            #print(file_path)
            if (
                not file_path.is_file()
                or file_path.name == FILE_TREE_NAME
                or not _has_header(file_path)
            ):
                continue
            print(file_path)
            tasks.append((repo_name, file_path))
    # --shard i/n: this process maps every n-th file, starting at the i-th
    tasks = tasks[shard[0]::shard[1]]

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


def _write_match_papers(pmids: set[str], out_csv: Path) -> None:
    """Write pmid, doi_url, title, authors and license of each paper once.

    The full text is not included in the KG; only bibliographic metadata and
    the license are kept.
    """
    papers = pd.read_csv(
        PAPERS_CSV,
        usecols=["pmid", "doi", "title", "authors", "license", "license_url"],
        dtype=str,
    ).drop_duplicates("pmid")
    papers = papers[papers["pmid"].isin(pmids)]
    missing = pmids - set(papers["pmid"])
    if missing:
        papers = pd.concat([papers, pd.DataFrame({"pmid": sorted(missing)})])

    dois = papers["doi"].fillna("")
    papers["doi_url"] = ("https://doi.org/" + dois).where(dois != "")
    # only a Creative Commons URL is a real licence IRI; a text-mining policy
    # page (or no URL at all) is kept as a dct:rights statement instead
    is_cc = papers["license"].fillna("").str.startswith("cc")
    papers["license_iri"] = papers["license_url"].where(is_cc)
    papers = papers[
        ["pmid", "doi_url", "title", "authors", "license", "license_iri"]
    ].sort_values("pmid")
    papers.to_csv(out_csv, index=False)
    tqdm.write(f"{len(papers)} papers -> {out_csv}")


REDU_TSV = Path("test/data/redu_metadata.tsv")


# Mass spectrometry data and archive extensions. Only these are stripped, and
# repeatedly, so x.raw.zip, x.wiff.scan and x.mzML all key as x, while a dot
# inside a sample name (S1.2) is kept.
MS_FILE_EXTENSIONS = {
    "raw", "wiff", "wiff2", "scan", "mzml", "mzxml", "mzdata", "mzdata.xml", "cdf",
    "netcdf", "d", "mgf", "lcd", "qgd", "baf", "tdf", "yep", "fid", "ser", "ms",
    "zip", "gz", "tar", "tgz", "7z", "rar",
}
_EXT_RE = re.compile(r"^(.+)\.([A-Za-z0-9]+)$")


def _strip_ext(path: str) -> str:
    path = path.lower()
    while (m := _EXT_RE.match(path)) and m.group(2) in MS_FILE_EXTENSIONS:
        path = m.group(1)
    return path


def _vendor_dir(path: str) -> str:
    """Cut a path inside a vendor folder (Agilent/Bruker x.d/) at that folder.

    MetaboLights lists the files inside (x.D/AcqData/..., x.D/data.ms) where
    ReDU lists the folder or its conversion (x.mzML).
    """
    parts = path.split("/")
    for i, part in enumerate(parts[:-1]):
        if part.lower().endswith(".d"):
            return "/".join(parts[: i + 1])
    return path


def _redu_path_key(path: str) -> str:
    """A MASSIVE file path without its top folder nor extension.

    The same file is ``peak/x.mzXML``, ``spectrum/x.mzXML`` or
    ``ccms_peak/x.mzML`` depending on who lists it.
    """
    path = _vendor_dir(path)
    return _strip_ext(path.split("/", 1)[1] if "/" in path else path)


def _redu_stem_key(path: str) -> str:
    return _strip_ext(_vendor_dir(path).rsplit("/", 1)[-1])


def _redu_parent_stem_key(path: str) -> str:
    """Parent folder and file name: tells apart a NEG/x and a POS/x whose
    paths differ above (RAW_FILES against DERIVED_FILES)."""
    parts = _vendor_dir(path).rsplit("/", 2)
    return "/".join([parts[-2].lower(), _strip_ext(parts[-1])]) if len(parts) > 1 else _strip_ext(parts[-1])


class ReduFileUsis:
    """Find the Pan-ReDU USI of a MASSIVE raw file.

    The file is looked up by dataset and path (top folder and extension
    aside), then by parent folder and file name, then by file name alone. A key held by two ReDU files of a
    dataset is dropped rather than guessed. A file ReDU does not list (often
    a blank or a wash) gets ``mzspec:<dataset>:<path>``, the ReDU format.
    """

    def __init__(self, redu_tsv: Path = REDU_TSV, accession_prefix: str | tuple = "MSV"):
        redu = pd.read_csv(
            redu_tsv, sep="\t", usecols=["ATTRIBUTE_DatasetAccession", "USI"], dtype=str
        ).dropna().drop_duplicates()
        redu = redu[redu["ATTRIBUTE_DatasetAccession"].str.startswith(accession_prefix)]
        self.usis = set(redu["USI"])
        path = redu["USI"].str.split(":", n=2).str[2]
        self.by_path = self._unique(redu, path.map(_redu_path_key))
        self.by_parent_stem = self._unique(redu, path.map(_redu_parent_stem_key))
        self.by_stem = self._unique(redu, path.map(_redu_stem_key))
        self.cache: dict[tuple[str, str], str] = {}

    @staticmethod
    def _unique(redu: pd.DataFrame, key: pd.Series) -> dict[tuple[str, str], str]:
        keyed = redu.assign(key=key).drop_duplicates(
            ["ATTRIBUTE_DatasetAccession", "key"], keep=False
        )
        return dict(zip(zip(keyed["ATTRIBUTE_DatasetAccession"], keyed["key"]), keyed["USI"]))

    def find(self, massive_id: str, path: str) -> str | None:
        """The USI Pan-ReDU lists for this file, extension aside, or None."""
        return (
            self.by_path.get((massive_id, _redu_path_key(path)))
            or self.by_parent_stem.get((massive_id, _redu_parent_stem_key(path)))
            or self.by_stem.get((massive_id, _redu_stem_key(path)))
        )

    def __call__(self, massive_id: str, path: str) -> str:
        usi = self.cache.get((massive_id, path))
        if usi is None:
            usi = self.find(massive_id, path) or f"mzspec:{massive_id}:{path}"
            self.cache[(massive_id, path)] = usi
        return usi


# data file paths of a study, written by data_retriever/download_studies.py
FILE_TREE_NAME = "file_tree.json"


_ARCHIVE_EXTENSIONS = (".zip", ".gz", ".tar.gz", ".tgz", ".tar", ".7z", ".rar")

# what follows a sample name in the files of its polarities: x+.raw, x-.raw,
# x_pos.mzML, x-negative.mzML
_POLARITY_MARK = re.compile(r"^[-_ .]?([+-]|pos(itive)?|neg(ative)?)$", re.IGNORECASE)
# a polarity word in a folder or file name: Neg/, HILIC_pos_QE/, x-NEG1.raw
_POLARITY_WORD = re.compile(r"(?<![a-z])(pos|neg)(?=itive|ative|[^a-z]|$)")
# the same marks glued to a word in camelCase (mzXMLNeg, mzXMLPos), and the
# ions of capillary electrophoresis folders (Anion = negative, Cation = positive)
_POLARITY_CAMEL = re.compile(r"(?<=[A-Za-z0-9])(Pos|Neg)(?:itive|ative)?(?![a-z])")
# words of a column or chromatography description that name no phase
_CHROM_STOPWORDS = {
    "the", "and", "with", "for", "column", "waters", "agilent", "thermo", "phenomenex",
    "acquity", "inc", "lc", "ms", "hplc", "uplc", "mzml", "mzxml", "raw", "data",
    "file", "files", "folder", "metabolites", "metabolite", "um", "mm", "min",
}


def _tokens(text: str) -> set[str]:
    """Lower-case words (letters and digits) of a path or description."""
    return set(re.findall(r"[a-z0-9]+", text.lower()))
# the end of one file name in a list of several: "a (1).mzML b (1).mzML"
_AFTER_DATA_EXT = re.compile(
    r"(\.(?:mzml|mzxml|mzdata|raw|wiff|cdf|d))(?:\s*[,;/]\s*|\s+)(?=\S)", re.IGNORECASE
)


def _split_after_data_ext(names: str) -> list[str]:
    return _AFTER_DATA_EXT.sub("\\1\0", names).split("\0")


class RepoFileUsis:
    """Find the USI of a file an ISA assay or a mwTab RAW_FILE_NAME names.

    Pan-ReDU's USI is ``mzspec:<study>:<path>`` with the path of the file in
    the study tree (MetaboLights FILES/..., Workbench archive path), which
    the metadata gives only partly: a file name without its folder, another
    extension (x.raw for the x.mzML of the tree), or none. The name is
    looked up in the study's FILE_TREE_NAME by exact path, then by path
    suffix, then by parent folder and stem, then by stem. When several tree
    files fit, the one Pan-ReDU lists is taken; if that leaves several, none
    is. A study without a tree, or a name the tree lacks, falls back on the
    Pan-ReDU listing (ReduFileUsis).
    """

    def __init__(self, roots: tuple[Path, ...] = (MTBLS_DIR, MW_DIR)):
        self.roots = roots
        self.redu = ReduFileUsis(accession_prefix=("MTBLS", "ST"))
        self.trees: dict[str, dict | None] = {}
        self.cache: dict[tuple[str, str], str] = {}

    def _tree(self, study_id: str) -> dict | None:
        if study_id not in self.trees:
            tree = None
            for root in self.roots:
                path = root / study_id / FILE_TREE_NAME
                files = json.loads(path.read_text())["files"] if path.exists() else []
                # an empty listing (some Workbench archives) is no tree
                if files:
                    tree = {"paths": set(files), "by_name": {}, "by_parent_stem": {}, "by_stem": {}}
                    for f in files:
                        tree["by_name"].setdefault(f.rsplit("/", 1)[-1].lower(), []).append(f)
                        tree["by_parent_stem"].setdefault(_redu_parent_stem_key(f), []).append(f)
                        tree["by_stem"].setdefault(_redu_stem_key(f), []).append(f)
                    break
            self.trees[study_id] = tree
        return self.trees[study_id]

    def _pick(self, study_id: str, candidates: list[str]) -> str | None:
        if len(candidates) == 1:
            return candidates[0]
        listed = [c for c in candidates if f"mzspec:{study_id}:{c}" in self.redu.usis]
        return listed[0] if len(listed) == 1 else None

    def _resolve(self, study_id: str, name: str) -> str | None:
        tree = self._tree(study_id)
        if tree is None:
            return None
        if name in tree["paths"]:
            return name
        lower = name.lower()
        base = lower.rsplit("/", 1)[-1]
        suffix = [
            p for p in tree["by_name"].get(base, [])
            if p.lower() == lower or p.lower().endswith("/" + lower)
        ]
        return (
            self._pick(study_id, suffix)
            or ("/" in name and self._pick(study_id, tree["by_parent_stem"].get(_redu_parent_stem_key(name), [])))
            or self._pick(study_id, tree["by_stem"].get(_redu_stem_key(name), []))
            or None
        )

    def _listed(self, study_id: str, path: str) -> bool:
        return f"mzspec:{study_id}:{path}" in self.redu.usis

    def _narrow(self, paths: list[str], mode: str, chromatography: tuple[str, ...]) -> list[str]:
        """Files of the same name kept for an analysis: those of its
        polarity, else the unmarked ones its chromatography picks."""
        if mode in ("pos", "neg"):
            marked_mode = [p for p in paths if self._polarity(p) == mode]
            if marked_mode:
                paths = marked_mode
            else:
                # no folder tells the polarity: the files of the other
                # polarity are out, the unmarked ones (HILIC/, AMIDE/) stay
                # and only the chromatography may pick one of them
                unmarked = [p for p in paths if self._polarity(p) is None]
                paths = self._by_chromatography(unmarked, chromatography)
                paths = paths if len(paths) == 1 else []
        if len(paths) > 1 and chromatography:
            paths = self._by_chromatography(paths, chromatography)
        return paths

    def _siblings(
        self, study_id: str, paths: list[str], mode: str = "", chromatography: tuple[str, ...] = ()
    ) -> list[str]:
        """Paths, plus the converted copy Pan-ReDU lists of a file it does
        not (x.raw named, x.mzML listed): same folder and stem first, else
        same stem anywhere in the tree when that is a single file (or, with
        several copies, the one of the analysis polarity or column)."""
        tree = self._tree(study_id)
        out = list(paths)
        for path in paths:
            if self._listed(study_id, path):
                continue
            listed = [
                p for p in tree["by_parent_stem"].get(_redu_parent_stem_key(path), [])
                if p != path and self._listed(study_id, p)
            ]
            if not listed:
                listed = [
                    p for p in tree["by_stem"].get(_redu_stem_key(path), [])
                    if p != path and self._listed(study_id, p)
                ]
                if len(listed) > 1:
                    # one copy per polarity or column (mzXMLNeg/, mzXMLPos/)
                    listed = self._narrow(listed, mode, chromatography)
                listed = listed if len(listed) == 1 else []
            out.extend(listed)
        return list(dict.fromkeys(out))

    @staticmethod
    def _polarity(path: str) -> str | None:
        """pos or neg, from the last polarity mark of a path (Neg/, x-pos.raw,
        mzXMLNeg/, Anion/ = neg, Cation/ = pos)."""
        hits = [(m.start(), m.group(1)[:3]) for m in _POLARITY_WORD.finditer(path.lower())]
        hits += [(m.start(), m.group(1).lower()) for m in _POLARITY_CAMEL.finditer(path)]
        hits += [
            (m.start(), "neg" if m.group(0) == "anion" else "pos")
            for m in re.finditer(r"(?<![a-z])(?:anion|cation)(?![a-z])", path.lower())
        ]
        return max(hits)[1] if hits else None

    @staticmethod
    def _by_chromatography(paths: list[str], hints: tuple[str, ...]) -> list[str]:
        """Narrow files of the same name to the folder of the analysis column.

        The words of a path that not all candidates share (HILIC against
        AMIDE) are compared with the words of each hint, the column name
        first, then the chromatography type: the XBridge Amide column of an
        analysis typed HILIC is the AMIDE folder, not the HILIC one. A hint
        that keeps none or all of the candidates tells nothing and the next
        one is tried.
        """
        words = [_tokens(p.rsplit("/", 1)[0]) for p in paths]
        common = set.intersection(*words) if words else set()
        for hint in hints:
            hint_words = _tokens(hint or "") - _CHROM_STOPWORDS
            kept = [p for p, w in zip(paths, words) if (w - common) & hint_words]
            if 0 < len(kept) < len(paths):
                return kept
        return paths

    def expand(
        self,
        study_id: str,
        name: str,
        ion_mode: str | None = None,
        chromatography: tuple[str, ...] = (),
    ) -> list[str]:
        """The tree files a mwTab RAW_FILE_NAME entry stands for.

        A name the tree holds stands for itself. Otherwise it may be several
        names, separated after their extension ("a (1).mzML b (1).mzML",
        "a.wiff/b.wiff") or by spaces without extension ("5_neg 5_neg2
        5_Pos"), taken when the tree holds each of them; a sample name whose
        files carry a polarity mark ("DS1-28-02" for DS1-28-02-.raw and
        DS1-28-02+.raw); or a stem several folders hold (Neg/x.mzXML,
        Pos/x.mzXML), narrowed to the analysis ``ion_mode`` and then to its
        ``chromatography`` (column name, type: HILIC/, AMIDE/). A file
        Pan-ReDU lists only as a converted copy brings that copy along.
        Anything else is kept as is.
        """
        tree = self._tree(study_id)
        clean = re.sub(r"^(\./|/)+", "", name.strip().replace("\\", "/"))
        if tree is None:
            return [name]
        mode = (ion_mode or "").strip().lower()[:3]
        path = self._resolve(study_id, clean)
        if path:
            return self._siblings(study_id, [path], mode, chromatography)
        for parts in (_split_after_data_ext(clean), clean.split()):
            parts = [p.strip() for p in parts if p.strip()]
            if len(parts) > 1:
                paths = [self._resolve(study_id, p) for p in parts]
                if all(paths):
                    return self._siblings(
                        study_id, list(dict.fromkeys(paths)), mode, chromatography
                    )
        stem = _redu_stem_key(clean)
        marked = [
            p for key, paths in tree["by_stem"].items()
            if key.startswith(stem) and _POLARITY_MARK.match(key[len(stem):])
            for p in paths
        ]
        if marked:
            return marked
        same = self._narrow(tree["by_stem"].get(stem, []), mode, chromatography)
        listed = [p for p in same if self._listed(study_id, p)]
        same = listed or same
        if 0 < len(same) <= 2:
            return self._siblings(study_id, same, mode, chromatography)
        return [name]

    def __call__(self, study_id: str, name: str) -> str:
        key = (study_id, name)
        usi = self.cache.get(key)
        if usi is None:
            clean = re.sub(r"^(\./|/)+", "", str(name).strip().replace("\\", "/"))
            path = self._resolve(study_id, clean)
            if path:
                usi = f"mzspec:{study_id}:{path}"
                # Pan-ReDU lists x.raw.zip where the repository now holds
                # the unzipped x.raw: the file is the same, so is its node
                for ext in _ARCHIVE_EXTENSIONS:
                    if usi not in self.redu.usis and usi + ext in self.redu.usis:
                        usi += ext
                # ... or lists the same file under another extension:
                # x.d.tar.gz / x.d.zip, x.raw.rar / x.raw.zip, x.CDF.gz /
                # x.CDF.zip, or the converted copy (x.d.zip / x.mzML.zip).
                # The match is on the file name without its extensions,
                # and only taken when Pan-ReDU has a single such file.
                if usi not in self.redu.usis:
                    usi = self.redu.find(study_id, path) or usi
            else:
                usi = self.redu(study_id, clean)
            self.cache[key] = usi
        return usi


def spectrum_matches_source(
    matches_json: Path = ALL_MATCHES_JSON,
    out_csv: Path = SPECTRUM_MATCHES_CSV,
    papers_csv: Path = SPECTRUM_MATCH_PAPERS_CSV,
) -> int:
    """Write one CSV row per (GNPS task spectrum, MASSIVE dataset spectrum) hit.

    Each hit carries the PMID of the paper its task was found in, the
    GNPS task and the MASSIVE dataset searched: each record is one (pmid,
    task_id, massive_id) row of ``data_retriever/job_massive_llm.csv``. The
    papers themselves go to ``papers_csv``.

    The two spectrum IRIs are computed here, as morph-kgc mints them, and the
    match uuid with the same shortuuid scheme as ``utils/udf.py``, so that the
    SQL loader can read them instead of rebuilding them row by row.

    The combined JSON is several GB, but batch_similar_spectra writes one
    task record per line, so it is decoded one record at a time. Query keys
    that are not scan numbers (an MGF title fallback) cannot form a USI and
    are skipped.
    """
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    n_rows = n_skipped = 0
    pmids: set[str] = set()
    file_usi = ReduFileUsis()
    with open(matches_json) as src, open(out_csv, "w", newline="") as dst:
        writer = csv.writer(dst)
        writer.writerow(
            [
                "gnps_usi",
                "cosine",
                "massive_usi_scan",
                "massive_mzml_usi",
                "pmid",
                "task_id",
                "massive_id",
                "gnps_spectrum_iri",
                "massive_spectrum_iri",
                "spectrum_match_uuid",
            ]
        )
        for line in tqdm(src, desc="spectrum matches", unit="task"):
            line = line.strip().strip(",")
            if line in ("", "[", "]"):
                continue
            record = json.loads(line)
            task_id, massive_id = record["task_id"], record["massive_id"]
            gnps2 = record["query_mgf"].endswith("nf_output/clustering/specs_ms.mgf")
            pmid = str(record["pmid"])
            pmids.add(pmid)
            for query, hits in record["matches"].items():
                if not query.isdigit():
                    n_skipped += 1
                    continue
                gnps_usi = _gnps_spectrum_usi(task_id, query, gnps2)
                gnps_iri = _spectrum_iri(gnps_usi)

                def _match_row(hit):
                    massive_usi_scan = f"mzspec:{massive_id}:{hit['file']}:scan:{hit['scan']}"
                    return (
                        gnps_usi,
                        hit["score"],
                        massive_usi_scan,
                        file_usi(massive_id, hit["file"]),
                        pmid,
                        task_id,
                        massive_id,
                        gnps_iri,
                        _spectrum_iri(massive_usi_scan),
                        _spectrum_match_uuid(gnps_usi, massive_usi_scan),
                    )

                writer.writerows(_match_row(hit) for hit in hits)
                n_rows += len(hits)
            del record
    tqdm.write(
        f"{n_rows} spectrum matches -> {out_csv}"
        + (f" ({n_skipped} non-scan queries skipped)" if n_skipped else "")
    )
    _write_match_papers(pmids, papers_csv)
    return n_rows


SPECTRUM_MATCH_TEMPLATE = "spectrum_match.ttl"
KG_DIR = Path("mapping/kg")
SPECTRUM_MATCH_TMP = Path("mapping/tmp_spectrum_match")
SPECTRUM_MATCH_CHUNK_ROWS = 1_000_000


def spectrum_match_kg(chunk_rows: int = SPECTRUM_MATCH_CHUNK_ROWS) -> int:
    """Materialize spectrum_match.ttl into gzipped N-Triples parts.

    The matches CSV holds tens of millions of rows: as one rdflib graph it
    needs hours and a ~25 GB Turtle file. Each chunk is instead written by
    morph-kgc straight to N-Triples and gzipped into
    ``mapping/kg/spectrum_match_<n>.nt.gz``, which Virtuoso's bulk loader
    reads as is. A chunk only carries the papers its rows cite, so the full
    texts are not repeated in every part; triples shared by two parts
    (datasets, tasks, files) are merged on load.
    """
    for old in KG_DIR.glob("spectrum_match_*.nt.gz"):
        old.unlink()
    if SPECTRUM_MATCH_TMP.exists():
        shutil.rmtree(SPECTRUM_MATCH_TMP)
    SPECTRUM_MATCH_TMP.mkdir(parents=True)
    matches_csv = SPECTRUM_MATCH_TMP / "spectrum_matches.csv"
    papers_csv = SPECTRUM_MATCH_TMP / "spectrum_match_papers.csv"
    nt_path = SPECTRUM_MATCH_TMP / "part.nt"

    mapping = (Path(MAPPING_FOLDER) / SPECTRUM_MATCH_TEMPLATE).read_text()
    for name, chunk_path in (
        ("spectrum_matches.csv", matches_csv),
        ("spectrum_match_papers.csv", papers_csv),
    ):
        mapping, n = re.subn(
            rf'rml:source "[^"]*{re.escape(name)}"', f'rml:source "{chunk_path}"', mapping
        )
        if not n:
            raise ValueError(f"{SPECTRUM_MATCH_TEMPLATE} has no rml:source for {name}")
    mapping_path = SPECTRUM_MATCH_TMP / SPECTRUM_MATCH_TEMPLATE
    mapping_path.write_text(mapping)
    config_path = SPECTRUM_MATCH_TMP / "config.ini"
    config_path.write_text(
        "[CONFIGURATION]\n"
        f"logging_level={LOGS_LEVEL}\n"
        "udfs=utils/udf.py\n"
        f"output_file={nt_path}\n"
        "output_format=N-TRIPLES\n"
        "[DataSource]\n"
        f"mappings: {mapping_path}\n"
    )

    papers = pd.read_csv(SPECTRUM_MATCH_PAPERS_CSV, dtype=str)
    # ~360 bytes a row: a rough total for the progress bar
    total = SPECTRUM_MATCHES_CSV.stat().st_size // 360 // chunk_rows + 1
    n_parts = 0
    chunks = pd.read_csv(SPECTRUM_MATCHES_CSV, dtype=str, chunksize=chunk_rows)
    for n_parts, chunk in enumerate(tqdm(chunks, total=total, desc="spectrum match KG", unit="part"), 1):
        chunk.to_csv(matches_csv, index=False)
        papers[papers["pmid"].isin(chunk["pmid"])].to_csv(papers_csv, index=False)
        subprocess.run([sys.executable, "-m", "morph_kgc", str(config_path)], check=True)
        part = KG_DIR / f"spectrum_match_{n_parts:04d}.nt.gz"
        with open(nt_path, "rb") as src, gzip.open(part, "wb", compresslevel=5) as dst:
            shutil.copyfileobj(src, dst, length=16 * 1024 * 1024)
        nt_path.unlink()
    shutil.rmtree(SPECTRUM_MATCH_TMP)
    tqdm.write(f"{n_parts} spectrum match parts -> {KG_DIR}/spectrum_match_*.nt.gz")
    return n_parts


SOURCE_CHOICES = (
    "metadata", "local", "both", "spectrum-matches", "spectrum-match-kg", "chebi"
)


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
             "'local' (GNPS jobs), 'both', or 'spectrum-matches' (GNPS task "
             "spectrum to MASSIVE spectrum cosine hits, written to "
             f"{SPECTRUM_MATCHES_CSV}), or 'spectrum-match-kg' (that CSV "
             "mapped by spectrum_match.ttl into gzipped N-Triples parts in "
             f"{KG_DIR}), or 'chebi' (add the ChEBI columns to the "
             "gnps_data.csv files already in mapping/csv_output/GNPS). "
             "Default: local.",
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
        "--abundance",
        action="store_true",
        help="Also materialize the per-sample abundance values of FBMN "
             "quantification tables. Off by default: the feature rows are "
             "mapped without their sample and abundance columns. "
             "MetaboLights and Metabolomics Workbench always map which "
             "raw files each annotation was derived from, never the values.",
    )
    parser.add_argument(
        "--shard",
        default="0/1",
        help="i/n: map only every n-th local file, starting at the i-th, to "
             "run n processes side by side. "
             "Default: 0/1, all files.",
    )
    parser.add_argument(
        "--repos",
        default="GNPS,MTBLS,MW",
        help="Comma-separated local repositories to map (GNPS, MTBLS, MW). "
             "Default: all.",
    )
    args = parser.parse_args()
    shard = tuple(int(x) for x in args.shard.split("/"))
    repos = tuple(r.strip().upper() for r in args.repos.split(","))

    materialize = not args.csv_only

    if args.source == "spectrum-matches":
        spectrum_matches_source()
        return 0
    if args.source == "chebi":
        chebi_csv_source()
        return 0
    if args.source == "spectrum-match-kg":
        spectrum_match_kg()
        return 0

    # jobs first: the metadata keeps only the samples they reached
    if args.source in ("local", "both"):
        iterate_local_sources(
            rewrite=args.rewrite,
            materialize=materialize,
            materialize_abundance=args.abundance,
            shard=shard,
            repos=repos,
        )
    if args.source in ("metadata", "both"):
        metadata_source(rewrite=args.rewrite, materialize=materialize)
    return 0


if __name__ == "__main__":
    sys.exit(main())
