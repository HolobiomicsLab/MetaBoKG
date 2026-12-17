"""Fetch supplementary files for the papers cited by the MetaBoKG competency questions.

Mirrors the PMC-OA / Europe PMC approach of Integration_omics/Full_pipeline/supp_and_markdown.py,
but is tailored to the CQ source papers and downloads every non-image media file listed in the
PMC Open Access metadata for each paper (supplementary PDFs, XLSX, CSV, DOCX, ZIP, ...).

Run:  python data_retriever/fetch_supplementary.py [--force]
Output: data_retriever/supp_info/<pmcid>/<files> (+ metadata.json)
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data_retriever" / "supp_info"
PAPERS_CSV = ROOT / "data_retriever" / "papers_summary.csv"

PMC_OA_BUCKET = "https://pmc-oa-opendata.s3.amazonaws.com/"
PMC_OA_METADATA = PMC_OA_BUCKET + "metadata/{pmcid}.1.json"
EUROPEPMC_SUPPL = "https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/supplementaryFiles"
IDCONV = "https://www.ncbi.nlm.nih.gov/pmc/utils/idconv/v1.0/"

# (label, DOI) of every source paper discussed for mapping/CQ/asb_competency_questions.md.
PAPERS = [
    ("CQ01/CQ18 Schmid 2021", "10.1038/s41467-021-23953-9"),
    ("CQ02 MetFrag 2016", "10.1186/s13321-016-0115-9"),
    ("CQ03 Wadie 2025", "10.1093/bioadv/vbaf100"),
    ("CQ04 NP3 2024", "10.1021/acs.analchem.3c05829"),
    ("CQ07 MSMetaEnhancer 2022", "10.21105/joss.04494"),
    ("CQ08 QComics 2024", "10.1021/acs.analchem.3c03660"),
    ("CQ09 MolNetEnhancer 2019", "10.3390/metabo9070144"),
    ("CQ10/CQ22 Inventa 2022", "10.3389/fmolb.2022.1028334"),
    ("CQ14 TidyMass 2022", "10.1038/s41467-022-32155-w"),
    ("CQ15 Zhao 2025", "10.1038/s41467-025-65993-5"),
    ("CQ19 ReDU 2020", "10.1038/s41592-020-0916-7"),
    ("CQ21 PoDP 2021", "10.1038/s41589-020-00724-z"),
    ("CQ43 Gentry 2023", "10.1038/s41586-023-06906-8"),
]

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".tif", ".tiff", ".svg", ".eps"}
HEADERS = {"User-Agent": "MetaBoKG supplementary fetcher (research)"}


def http_get(url: str, **params) -> requests.Response:
    for attempt in range(3):
        try:
            r = requests.get(url, params=params or None, headers=HEADERS, timeout=120)
            r.raise_for_status()
            return r
        except Exception:
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))
    raise AssertionError


def lookup_pmcid(doi: str) -> tuple[str, str]:
    """Resolve (pmcid, pmid) from a DOI using the NCBI ID converter."""
    rec = http_get(IDCONV, ids=doi, format="json", tool="metabokg", email="m@example.com").json().get("records", [{}])[0]
    return rec.get("pmcid", "") or "", str(rec.get("pmid", "") or "")


def suffix(name: str) -> str:
    return Path(name).suffix.lower()


def extract_zip(path: Path) -> None:
    """Extract a supplementary archive next to itself as <stem>_extracted/ (best effort)."""
    if not zipfile.is_zipfile(path):
        return
    target = path.with_name(path.stem + "_extracted")
    target.mkdir(exist_ok=True)
    with zipfile.ZipFile(path) as zf:
        zf.extractall(target)


def fetch_paper(label: str, doi: str, force: bool) -> dict:
    pmcid, pmid = lookup_pmcid(doi)
    if not pmcid:
        print(f"[skip] {label}: no PMCID for {doi}")
        return {"label": label, "doi": doi, "pmid": pmid, "pmcid": "", "status": "no-pmcid"}

    out = OUT_DIR / pmcid
    out.mkdir(parents=True, exist_ok=True)
    meta_path = out / "metadata.json"
    files = []
    status = "metadata-error"
    try:
        meta = http_get(PMC_OA_METADATA.format(pmcid=pmcid)).json()
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        urls = meta.get("media_urls", [])
        wanted = [u for u in urls if suffix(u.split("/")[-1].split("?")[0]) not in IMAGE_SUFFIXES]
        for u in wanted:
            name = Path(u.split("/")[-1].split("?")[0]).name
            target = out / name
            if force or not target.exists() or target.stat().st_size == 0:
                url = PMC_OA_BUCKET + u.split("s3://pmc-oa-opendata/", 1)[-1].split("?")[0]
                target.write_bytes(http_get(url).content)
            if suffix(name) == ".zip":
                extract_zip(target)
            files.append(str(target))
        status = "ok" if files else "no-supp-oa"
        if not files:
            # Fallback: Europe PMC supplementaryFiles archive.
            try:
                r = http_get(EUROPEPMC_SUPPL.format(pmcid=pmcid))
                if r.content[:2] == b"PK":
                    zip_path = out / f"{pmcid}_supplementaryFiles.zip"
                    zip_path.write_bytes(r.content)
                    extract_zip(zip_path)
                    files.append(str(zip_path))
                    status = "ok-europepmc"
                else:
                    print(f"[warn] {label}: Europe PMC has no supplementary archive (not open access)")
            except Exception as exc:
                print(f"[warn] {label}: Europe PMC fallback failed: {exc}")
    except Exception as exc:
        print(f"[warn] {label}: {type(exc).__name__}: {exc}")

    print(f"[{status:15}] {label}: {pmcid} ({len(files)} files)")
    return {"label": label, "doi": doi, "pmid": pmid, "pmcid": pmcid, "status": status, "files": files}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    results = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {pool.submit(fetch_paper, label, doi, args.force): (label, doi) for label, doi in PAPERS}
        for fut in as_completed(futs):
            try:
                results.append(fut.result())
            except Exception as exc:
                print(f"[error] {futs[fut]}: {exc}")
    summary = OUT_DIR / "index.csv"
    with summary.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["label", "doi", "pmid", "pmcid", "status", "files"])
        w.writeheader()
        for r in sorted(results, key=lambda x: x["label"]):
            w.writerow({**r, "files": "; ".join(r.get("files", []))})
    print(f"\nSummary -> {summary}")


if __name__ == "__main__":
    main()
