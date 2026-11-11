"""
Data retriever for papers citing the GNPS and/or FBMN papers.
Citing PMIDs are retrieved from the NIH iCite API (https://icite.od.nih.gov/api).
Downloads full-text PDFs via the PMC AWS S3 Cloud Service (open access).
Falls back to PMC XML/TXT if PDF is unavailable.
Papers already on disk are not downloaded again.
Keeps a single papers_summary.csv: metadata, abstract and download status of every
paper, plus the columns the later stages add, which are carried over between runs.

PMC AWS Cloud Service documentation:
  https://www.ncbi.nlm.nih.gov/pmc/tools/cloud-service/
"""

import time
import re
import csv
import json
import logging
import requests
from pathlib import Path
from xml.etree import ElementTree as ET

# ── Configuration ────────────────────────────────────────────────────────────
SOURCE_PMIDS = ("27504778", "32839597")  # GNPS, FBMN
OUTPUT_DIR  = Path(__file__).parent / "papers"
CSV_OUTPUT  = Path(__file__).parent / "papers_summary.csv"

ICITE_BASE    = "https://icite.od.nih.gov/api"
ENTREZ_BASE   = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
NCBI_EMAIL    = "user@example.com"          # replace with your e-mail if needed

# PMC AWS S3 Cloud Service – world-readable, no account required
PMC_S3_BASE   = "https://pmc-oa-opendata.s3.amazonaws.com"
PMC_META_URL  = f"{PMC_S3_BASE}/metadata/{{pmcid}}.{{version}}.json"
PMC_PDF_S3    = f"{PMC_S3_BASE}/{{pmcid}}.{{version}}/{{pmcid}}.{{version}}.pdf"
PMC_TXT_S3    = f"{PMC_S3_BASE}/{{pmcid}}.{{version}}/{{pmcid}}.{{version}}.txt"
PMC_XML_S3    = f"{PMC_S3_BASE}/{{pmcid}}.{{version}}/{{pmcid}}.{{version}}.xml"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

# File extensions to attempt, in priority order (pdf preferred over txt/xml)
DOWNLOAD_PRIORITY = ["pdf", "txt", "xml"]

# ── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)


# ── PubMed helpers ───────────────────────────────────────────────────────────

def fetch_citing_pmids(source_pmid: str) -> list[str]:
    """Return PMIDs of all articles that cite *source_pmid* via the NIH iCite API."""
    log.info("Fetching citing PMIDs for PMID %s via iCite…", source_pmid)
    url = f"{ICITE_BASE}/pubs?pmids={source_pmid}"
    resp = requests.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    pubs = data.get("data", [])
    if not pubs:
        log.warning("iCite returned no data for PMID %s.", source_pmid)
        return []

    cited_by = pubs[0].get("cited_by", []) or []
    pmids = [str(p) for p in cited_by]
    log.info("  Found %d citing articles.", len(pmids))
    return pmids


def fetch_metadata_batch(pmids: list[str]) -> list[dict]:
    """Fetch title, authors, journal, year, DOI, PMCID for a list of PMIDs."""
    if not pmids:
        return []
    log.info("Fetching metadata for %d PMIDs…", len(pmids))
    ids_str = ",".join(pmids)
    efetch_url = (
        f"{ENTREZ_BASE}/efetch.fcgi"
        f"?db=pubmed&id={ids_str}&rettype=xml&retmode=xml&email={NCBI_EMAIL}"
    )
    resp = requests.get(efetch_url, headers=HEADERS, timeout=60)
    resp.raise_for_status()
    root = ET.fromstring(resp.text)

    records = []
    for article in root.findall(".//PubmedArticle"):
        pmid_el = article.find(".//PMID")
        pmid    = pmid_el.text if pmid_el is not None else ""

        title_el = article.find(".//ArticleTitle")
        # itertext: .text stops at the first inline tag (<i>, <sup>, ...)
        title    = "".join(title_el.itertext()).strip() if title_el is not None else ""

        # Authors
        authors = []
        for author in article.findall(".//Author"):
            last  = author.findtext("LastName", "")
            first = author.findtext("ForeName", "") or author.findtext("Initials", "")
            if last:
                authors.append(f"{last} {first}".strip())
        authors_str = "; ".join(authors[:5]) + (" et al." if len(authors) > 5 else "")

        # Journal + year
        journal = article.findtext(".//Journal/Title", "")
        year_el = article.find(".//PubDate/Year")
        if year_el is None:
            year_el = article.find(".//PubDate/MedlineDate")
        year = (year_el.text or "")[:4] if year_el is not None else ""

        # DOI
        doi = ""
        for id_el in article.findall(".//ArticleId"):
            if id_el.get("IdType") == "doi":
                doi = id_el.text or ""
                break

        # PMCID
        pmcid = ""
        for id_el in article.findall(".//ArticleId"):
            if id_el.get("IdType") == "pmc":
                pmcid = id_el.text or ""
                break

        # Abstract
        abstract_parts = article.findall(".//AbstractText")
        abstract = " ".join(
            (el.get("Label", "") + ": " if el.get("Label") else "") + "".join(el.itertext())
            for el in abstract_parts
        ).strip()

        records.append({
            "pmid": pmid,
            "title": title,
            "authors": authors_str,
            "journal": journal,
            "year": year,
            "doi": doi,
            "pmcid": pmcid,
            "abstract": abstract,
        })

    return records


# ── Download helpers ──────────────────────────────────────────────────────────

def sanitize_filename(name: str, max_len: int = 80) -> str:
    """Turn a string into a safe filesystem name."""
    name = re.sub(r'[^\w\s-]', '', name)
    name = re.sub(r'[\s]+', '_', name)
    return name[:max_len]


def _s3_url_to_https(s3_url: str) -> str:
    """Convert an S3 URL (s3://bucket/key) to an HTTPS URL, stripping md5 params."""
    s3_url = s3_url.split("?")[0]
    if s3_url.startswith("s3://"):
        without_scheme = s3_url[len("s3://"):]
        bucket, _, key = without_scheme.partition("/")
        return f"https://{bucket}.s3.amazonaws.com/{key}"
    return s3_url


def _fetch_pmc_metadata(pmcid: str, version: int = 1) -> dict | None:
    """
    Fetch the JSON metadata object for a given PMCID and version from the
    PMC AWS S3 Cloud Service.  Returns the parsed dict or None on failure.
    """
    url = PMC_META_URL.format(pmcid=pmcid, version=version)
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code == 200:
            return resp.json()
    except (requests.RequestException, json.JSONDecodeError) as exc:
        log.debug("    PMC S3 metadata fetch failed (v%d): %s", version, exc)
    return None


def _find_latest_version(pmcid: str, max_versions: int = 5) -> int:
    """
    Probe the PMC S3 metadata endpoint for version 1 … max_versions and
    return the highest version number that exists.  Defaults to 1.
    """
    latest = 0
    for v in range(1, max_versions + 1):
        meta = _fetch_pmc_metadata(pmcid, v)
        if meta is not None:
            latest = v
        else:
            break   # versions are consecutive; stop at first gap
    return max(latest, 1)


def try_download_pmc_aws(pmcid: str) -> tuple[bool, tuple | str]:
    """
    Download full text for *pmcid* from the PMC AWS S3 Cloud Service.

    Strategy:
      1. Fetch the JSON metadata object for the latest version.
      2. Use the pdf_url in the metadata (if present) to download the PDF.
      3. If no PDF URL, fall back to text_url, then xml_url.
      4. If the metadata fetch itself fails, try direct HTTPS construction
         for PDF → TXT → XML in order.

    Returns (success: bool, (url, ext, content) | "").
    """
    if not pmcid:
        return False, ""

    # Normalise: ensure "PMC" prefix
    if not pmcid.upper().startswith("PMC"):
        pmcid = f"PMC{pmcid}"

    version = _find_latest_version(pmcid)
    log.info("    PMC AWS: %s version %d", pmcid, version)

    meta = _fetch_pmc_metadata(pmcid, version)

    # Build list of (url, extension) to try in order
    candidates: list[tuple[str, str]] = []

    if meta:
        for field, ext in [("pdf_url", "pdf"), ("text_url", "txt"), ("xml_url", "xml")]:
            raw = meta.get(field)
            if raw:
                candidates.append((_s3_url_to_https(raw), ext))
    else:
        # Metadata unavailable – construct URLs directly
        for ext in DOWNLOAD_PRIORITY:
            if ext == "pdf":
                url = PMC_PDF_S3.format(pmcid=pmcid, version=version)
            elif ext == "txt":
                url = PMC_TXT_S3.format(pmcid=pmcid, version=version)
            else:
                url = PMC_XML_S3.format(pmcid=pmcid, version=version)
            candidates.append((url, ext))

    for url, ext in candidates:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=60, allow_redirects=True)
            if resp.status_code == 200 and len(resp.content) > 512:
                # Validate PDF magic bytes when extension is pdf
                if ext == "pdf" and b"%PDF" not in resp.content[:10]:
                    log.debug("    PMC S3 response is not a valid PDF – skipping.")
                    continue
                return True, (url, ext, resp.content)
        except requests.RequestException as exc:
            log.debug("    PMC S3 %s failed: %s", url, exc)

    return False, ""


def download_paper(record: dict, output_dir: Path) -> tuple[bool, str]:
    """
    Download full text for *record* from the PMC AWS S3 Cloud Service.
    Only articles with a PMCID (i.e. indexed in PMC) can be retrieved.
    Returns (downloaded: bool, filename: str).
    """
    pmcid      = record.get("pmcid", "")
    safe_title = sanitize_filename(record.get("title", record["pmid"]))

    # Match on the PMID alone: the title in the filename can change between runs
    for ext in DOWNLOAD_PRIORITY:
        candidate = next(iter(sorted(output_dir.glob(f"PMID{record['pmid']}_*.{ext}"))), None)
        if candidate is not None:
            log.info("  [PMID %s] Already on disk → %s", record["pmid"], candidate.name)
            return True, candidate.name

    if not pmcid:
        log.warning("  [PMID %s] No PMCID – cannot retrieve from PMC AWS S3.", record["pmid"])
        return False, ""

    log.info("  [PMID %s] Trying PMC AWS S3 (PMCID %s)…", record["pmid"], pmcid)
    success, result = try_download_pmc_aws(pmcid)

    if success and isinstance(result, tuple):
        _url, ext, content = result
        filename  = f"PMID{record['pmid']}_{safe_title}.{ext}"
        dest_path = output_dir / filename
        dest_path.write_bytes(content)
        log.info("    ✓ PMC AWS S3 [%s] → %s", ext.upper(), filename)
        return True, filename

    log.warning("  [PMID %s] Could not download from PMC AWS S3.", record["pmid"])
    return False, ""


# ── CSV output ────────────────────────────────────────────────────────────────

CSV_FIELDS = [
    "pmid", "title", "authors", "journal", "year",
    "doi", "pmcid", "abstract",
    "downloaded", "filename", "PMID_cited",
]
PIPE_SEP = " | "


def read_csv(path: Path) -> dict[str, dict]:
    """Rows of the summary CSV by PMID, empty on the first run."""
    if not path.exists():
        return {}
    with open(path, newline="", encoding="utf-8") as fh:
        return {row["pmid"]: row for row in csv.DictReader(fh)}


def write_csv(records: list[dict], path: Path) -> None:
    """Write summary CSV, keeping the columns the later stages added."""
    extra = list(dict.fromkeys(k for r in records for k in r if k not in CSV_FIELDS))
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS + extra, restval="")
        writer.writeheader()
        writer.writerows(records)
    log.info("CSV written → %s  (%d rows)", path, len(records))


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Collect citing PMIDs; a paper can cite both sources
    known = read_csv(CSV_OUTPUT)
    cited: dict[str, set[str]] = {
        pmid: set(filter(None, row.get("PMID_cited", "").split(PIPE_SEP)))
        for pmid, row in known.items()
    }
    for source in SOURCE_PMIDS:
        for pmid in fetch_citing_pmids(source):
            cited.setdefault(pmid, set()).add(source)
    if not cited:
        log.warning("No citing articles found. Exiting.")
        return
    pmids = sorted(cited)
    log.info("%d papers, %d of them new.", len(pmids), len(set(pmids) - set(known)))

    # 2. Fetch metadata (batches of 200 to stay within URL length limits)
    batch_size = 200
    fetched: dict[str, dict] = {}
    for i in range(0, len(pmids), batch_size):
        batch = pmids[i : i + batch_size]
        fetched.update((r["pmid"], r) for r in fetch_metadata_batch(batch))
        time.sleep(0.4)   # NCBI polite delay (≤3 req/s without API key)

    log.info("Metadata collected for %d articles.", len(fetched))

    # PubMed can leave a field empty or skip a paper: keep what the CSV already has
    all_records: list[dict] = []
    for pmid in pmids:
        new = {k: v for k, v in fetched.get(pmid, {}).items() if v}
        all_records.append(
            {"pmid": pmid}
            | known.get(pmid, {})
            | new
            | {"PMID_cited": PIPE_SEP.join(sorted(cited[pmid]))}
        )

    # 3. Download papers
    for idx, record in enumerate(all_records, 1):
        log.info("[%d/%d] PMID %s | %s", idx, len(all_records), record["pmid"], record["title"][:60])
        downloaded, filename = download_paper(record, OUTPUT_DIR)
        record["downloaded"] = "yes" if downloaded else "no"
        record["filename"]   = filename
        time.sleep(0.1)   # polite delay between downloads

    # 4. Write CSV
    write_csv(all_records, CSV_OUTPUT)

    # 5. Summary
    n_dl = sum(1 for r in all_records if r["downloaded"] == "yes")
    log.info("Done. %d / %d papers downloaded.", n_dl, len(all_records))
    log.info("Papers directory : %s", OUTPUT_DIR)
    log.info("CSV summary      : %s", CSV_OUTPUT)


if __name__ == "__main__":
    main()
