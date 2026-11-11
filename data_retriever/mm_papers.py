"""
Collect the papers linked to the MetaboLights (mtbls_study/) and Metabolomics
Workbench (mw_study/) studies, download them from PMC and convert them to markdown.

Steps:
  1. Read the paper references of every study:
       - MetaboLights: `Study PubMed ID` and `Study Publication DOI` rows of i_Investigation.txt
       - Metabolomics Workbench: PMIDs and DOIs found in the `PUBLICATIONS` fields of the
         study JSON (the `PROJECT.DOI` field is the dataset DOI 10.21228/..., not a paper).
         The JSON is scanned as text because many files are not valid JSON.
  2. Look up the PMID of the papers that only have a DOI (PubMed esearch on [DOI]).
  3. Fetch PubMed metadata (title, authors, journal, year, DOI, PMCID, abstract).
  4. Download the open-access full text from PMC (PDF, else TXT or XML) into MM_papers/.
  5. Convert the papers to markdown with docling into MM_papers_md/.
  6. Write MM_papers_summary.csv (one row per paper, with the studies that cite it).

Papers already downloaded or converted are not processed again.

Usage (from the repository root):
    python -m data_retriever.mm_papers
    python -m data_retriever.mm_papers --skip-convert
"""

import argparse
import csv
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from data_retriever.pmid import (
    ENTREZ_BASE,
    HEADERS,
    NCBI_EMAIL,
    PIPE_SEP,
    download_paper,
    fetch_metadata_batch,
    log,
)

HERE = Path(__file__).parent
MTBLS_DIR = HERE / "mtbls_study"
MW_DIR = HERE / "mw_study"
PAPERS_DIR = HERE / "MM_papers"
MD_DIR = HERE / "MM_papers_md"
CSV_OUTPUT = HERE / "MM_papers_summary.csv"

CSV_FIELDS = [
    "pmid", "title", "authors", "journal", "year",
    "doi", "pmcid", "abstract",
    "downloaded", "filename", "converted",
    "studies", "sources",
]

MW_DATASET_DOI_PREFIX = "10.21228/"
DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>,;|]+")
PMID_RE = re.compile(r"(?:PMID:?\s*|pubmed\.ncbi\.nlm\.nih\.gov/|ncbi\.nlm\.nih\.gov/pubmed/)(\d{5,9})", re.I)


# ── Reference extraction ─────────────────────────────────────────────────────

def normalize_doi(raw: str) -> str:
    """Bare lower-case DOI, or "" if *raw* has none."""
    m = DOI_RE.search(raw)
    if not m:
        return ""
    doi = m.group(0).rstrip(".)]}").lower()
    return "" if doi.startswith("10.0000/") else doi  # placeholders like 10.0000/00000


def _isa_row(text: str, label: str) -> list[str]:
    """Values of an ISA-Tab investigation row, one per publication."""
    m = re.search(rf"^{re.escape(label)}\t(.*)$", text, re.M)
    if not m:
        return []
    return [v.strip().strip('"').strip() for v in m.group(1).split("\t")]


def mtbls_references(study_dir: Path) -> list[tuple[str, str]]:
    """(pmid, doi) pairs of a MetaboLights study."""
    inv = study_dir / "i_Investigation.txt"
    if not inv.exists():
        return []
    text = inv.read_text(encoding="utf-8", errors="ignore")
    pmids = _isa_row(text, "Study PubMed ID")
    dois = _isa_row(text, "Study Publication DOI")
    refs = []
    for i in range(max(len(pmids), len(dois))):
        pmid_raw = pmids[i] if i < len(pmids) else ""
        pmid_m = re.fullmatch(r"(\d{5,9})(?:\.0)?", pmid_raw)
        pmid = pmid_m.group(1) if pmid_m else ""
        doi = normalize_doi(dois[i]) if i < len(dois) else ""
        if pmid or doi:
            refs.append((pmid, doi))
    return refs


def mw_references(study_dir: Path) -> list[tuple[str, str]]:
    """(pmid, doi) pairs found in the PUBLICATIONS fields of a Workbench study."""
    refs = []
    for path in study_dir.glob("*.json"):
        raw = path.read_text(encoding="utf-8", errors="ignore")
        for value in re.findall(r'"PUBLICATIONS"\s*:\s*"((?:[^"\\]|\\.)*)"', raw):
            for pmid in PMID_RE.findall(value):
                refs.append((pmid, ""))
            for m in DOI_RE.finditer(value):
                doi = normalize_doi(m.group(0))
                if doi and not doi.startswith(MW_DATASET_DOI_PREFIX):
                    refs.append(("", doi))
    return list(dict.fromkeys(refs))


def collect_references() -> list[tuple[str, str, str, str]]:
    """(study_id, source, pmid, doi) for every reference of every study."""
    out = []
    for source, base, reader in (
        ("MetaboLights", MTBLS_DIR, mtbls_references),
        ("MetabolomicsWorkbench", MW_DIR, mw_references),
    ):
        studies = sorted(p for p in base.iterdir() if p.is_dir())
        n_with = 0
        for study_dir in studies:
            refs = reader(study_dir)
            n_with += bool(refs)
            out.extend((study_dir.name, source, pmid, doi) for pmid, doi in refs)
        log.info("%s: %d / %d studies reference a paper.", source, n_with, len(studies))
    return out


# ── DOI → PMID ───────────────────────────────────────────────────────────────

def search_pmids_by_doi(dois: list[str], batch_size: int = 50) -> list[str]:
    """PMIDs that PubMed returns for the DOIs (matched back to the DOI later)."""
    pmids: list[str] = []
    for i in range(0, len(dois), batch_size):
        batch = dois[i:i + batch_size]
        term = " OR ".join(f'"{d}"[DOI]' for d in batch)
        try:
            resp = requests.post(
                f"{ENTREZ_BASE}/esearch.fcgi",
                data={"db": "pubmed", "term": term, "retmode": "json",
                      "retmax": 10000, "email": NCBI_EMAIL},
                headers=HEADERS, timeout=60,
            )
            resp.raise_for_status()
            pmids.extend(resp.json()["esearchresult"].get("idlist", []))
        except (requests.RequestException, KeyError, ValueError) as exc:
            log.warning("esearch failed for DOI batch %d: %s", i // batch_size, exc)
        time.sleep(0.4)
    return list(dict.fromkeys(pmids))


def fetch_metadata(pmids: list[str], batch_size: int = 200) -> dict[str, dict]:
    fetched: dict[str, dict] = {}
    for i in range(0, len(pmids), batch_size):
        try:
            fetched.update((r["pmid"], r) for r in fetch_metadata_batch(pmids[i:i + batch_size]))
        except requests.RequestException as exc:
            log.warning("efetch failed for batch %d: %s", i // batch_size, exc)
        time.sleep(0.4)
    return fetched


# ── Markdown conversion ──────────────────────────────────────────────────────

def convert_papers(records: list[dict], papers_dir: Path, md_dir: Path) -> None:
    """Convert downloaded papers to markdown (PDF/XML with docling, TXT as is)."""
    todo = []
    for rec in records:
        if rec.get("downloaded") != "yes":
            rec["converted"] = "no"
            continue
        src = papers_dir / rec["filename"]
        md_path = md_dir / (src.stem + ".md")
        if md_path.exists():
            rec["converted"] = "yes"
        elif src.suffix == ".txt":
            md_path.write_text(src.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
            rec["converted"] = "yes"
        else:
            todo.append((rec, src, md_path))

    # A PDF can crash docling (segfault): the file being converted is written to
    # .converting, and a run that finds it there marks it as failed and skips it.
    in_progress = md_dir / ".converting"
    failed_list = md_dir / ".failed"
    failed = set(failed_list.read_text().split("\n")) - {""} if failed_list.exists() else set()
    if in_progress.exists():
        crashed = in_progress.read_text().strip()
        log.warning("Previous run crashed on %s: skipping it from now on.", crashed)
        failed.add(crashed)
        failed_list.write_text("\n".join(sorted(failed)) + "\n")
        in_progress.unlink()
    for rec, src, _ in todo:
        if src.name in failed:
            rec["converted"] = "no"
    todo = [t for t in todo if t[1].name not in failed]

    if not todo:
        return
    log.info("Converting %d paper(s) with docling…", len(todo))
    # Imported here: docling is slow to load and not needed for --skip-convert
    from docling.datamodel.base_models import ConversionStatus
    from data_retriever.find_massive_gnps import build_converter

    converter = build_converter()
    for idx, (rec, src, md_path) in enumerate(todo, 1):
        in_progress.write_text(src.name)
        try:
            res = converter.convert(str(src))
            if res.status in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
                md_path.write_text(res.document.export_to_markdown(), encoding="utf-8")
                rec["converted"] = "yes"
            else:
                log.warning("  %s: conversion status %s", src.name, res.status)
                rec["converted"] = "no"
        except Exception as exc:  # docling raises many exception types
            log.warning("  %s: conversion failed: %s", src.name, exc)
            rec["converted"] = "no"
        in_progress.unlink(missing_ok=True)
        log.info("[%d/%d] %s → %s", idx, len(todo), src.name, rec["converted"])


# ── CSV ──────────────────────────────────────────────────────────────────────

def paper_key(rec: dict) -> str:
    return rec.get("pmid") or f"doi:{rec.get('doi', '')}"


def read_csv(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    with open(path, newline="", encoding="utf-8") as fh:
        return {paper_key(row): row for row in csv.DictReader(fh)}


def write_csv(records: list[dict], path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS, restval="", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)
    log.info("CSV written → %s  (%d rows)", path, len(records))


# ── Main ─────────────────────────────────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--skip-download", action="store_true", help="Do not download papers from PMC.")
    p.add_argument("--skip-convert", action="store_true", help="Do not convert papers to markdown.")
    p.add_argument("--workers", type=int, default=8, help="Parallel PMC downloads (default: 8).")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    PAPERS_DIR.mkdir(parents=True, exist_ok=True)
    MD_DIR.mkdir(parents=True, exist_ok=True)

    # 1. References of every study
    refs = collect_references()
    direct_pmids = sorted({pmid for _, _, pmid, _ in refs if pmid})
    doi_only = sorted({doi for _, _, pmid, doi in refs if doi and not pmid})
    log.info("%d references: %d distinct PMIDs, %d distinct DOIs without PMID.",
             len(refs), len(direct_pmids), len(doi_only))

    # 2. DOI → PMID, checked against the DOI PubMed returns
    found = search_pmids_by_doi(doi_only)
    fetched = fetch_metadata(sorted(set(direct_pmids) | set(found)))
    doi_to_pmid = {r["doi"].lower(): pmid for pmid, r in fetched.items() if r.get("doi")}
    n_resolved = sum(1 for d in doi_only if d in doi_to_pmid)
    log.info("PMID found for %d / %d DOIs.", n_resolved, len(doi_only))

    # 3. One record per paper, keyed by PMID (or DOI when PubMed has none)
    known = read_csv(CSV_OUTPUT)
    papers: dict[str, dict] = {}
    for study, source, pmid, doi in refs:
        pmid = pmid or doi_to_pmid.get(doi, "")
        rec = {"pmid": pmid, "doi": doi} if pmid or doi else None
        if rec is None:
            continue
        key = paper_key(rec)
        if key not in papers:
            new = {k: v for k, v in fetched.get(pmid, {}).items() if v}
            papers[key] = rec | known.get(key, {}) | new | {"_studies": set(), "_sources": set()}
        papers[key]["_studies"].add(study)
        papers[key]["_sources"].add(source)

    records = sorted(papers.values(), key=lambda r: (not r["pmid"], r["pmid"].zfill(9), r["doi"]))
    for rec in records:
        rec["studies"] = PIPE_SEP.join(sorted(rec.pop("_studies")))
        rec["sources"] = PIPE_SEP.join(sorted(rec.pop("_sources")))
    log.info("%d distinct papers (%d with a PMID, %d with a PMCID).",
             len(records), sum(bool(r["pmid"]) for r in records), sum(bool(r.get("pmcid")) for r in records))

    # 4. Download from PMC
    if not args.skip_download:
        def _download(rec: dict) -> None:
            if not rec["pmid"]:
                # Not in PMC; keep a copy scihub_download.py may have fetched
                fname = rec.get("filename", "")
                ok = bool(fname) and (PAPERS_DIR / fname).exists()
                rec["downloaded"], rec["filename"] = ("yes", fname) if ok else ("no", "")
                return
            ok, filename = download_paper(rec, PAPERS_DIR)
            rec["downloaded"], rec["filename"] = ("yes" if ok else "no"), filename

        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(_download, records))
        write_csv(records, CSV_OUTPUT)  # keep the download results if conversion fails

    # 5. Markdown
    if not args.skip_convert:
        convert_papers(records, PAPERS_DIR, MD_DIR)

    # 6. Summary CSV
    write_csv(records, CSV_OUTPUT)
    log.info("Done. %d papers, %d downloaded, %d converted.",
             len(records),
             sum(r.get("downloaded") == "yes" for r in records),
             sum(r.get("converted") == "yes" for r in records))


if __name__ == "__main__":
    main()
