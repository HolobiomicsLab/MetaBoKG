"""
Data retriever for papers citing the GNPS and/or FBMN papers.
Citing PMIDs are retrieved from the NIH iCite API (https://icite.od.nih.gov/api).
Downloads full-text PDFs via the PMC AWS S3 Cloud Service (open access).
Falls back to PMC XML/TXT if PDF is unavailable.
Papers already on disk are not downloaded again.
Keeps a single papers_summary.csv: metadata, abstract, download status and the
per-article license (normalized) of every paper, plus the columns the later
stages add, which are carried over between runs.
Licenses are resolved from PMC (S3 metadata / Europe PMC) for articles with a
PMCID and from Crossref / OpenAlex for DOI-only records.  Run with
`--licenses-only` to (back)fill the license columns without re-downloading.

PMC AWS Cloud Service documentation:
  https://www.ncbi.nlm.nih.gov/pmc/tools/cloud-service/
"""

import argparse
import time
import re
import csv
import json
import logging
import shutil
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree as ET

# ── Configuration ────────────────────────────────────────────────────────────
SOURCE_PMIDS = ("27504778", "32839597")  # GNPS, FBMN
OUTPUT_DIR  = Path(__file__).parent / "papers"
MD_OUTPUT   = Path(__file__).parent / "papers_md"
GNPS_JOBS   = Path(__file__).parent / "gnps_jobs"
CSV_OUTPUT  = Path(__file__).parent / "papers_summary.csv"
JOB_LLM_CSV = Path(__file__).parent / "job_massive_llm.csv"

ICITE_BASE    = "https://icite.od.nih.gov/api"
ENTREZ_BASE   = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
NCBI_EMAIL    = "user@example.com"          # replace with your e-mail if needed
CONTACT_EMAIL = NCBI_EMAIL                   # used for Crossref / OpenAlex polite pools

LICENSE_CACHE = Path(__file__).parent / ".license_cache.json"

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
        medline = article.find("MedlineCitation")
        pmid_el = medline.find("PMID") if medline is not None else None
        pmid    = (pmid_el.text or "").strip() if pmid_el is not None else ""
        art     = medline.find("Article") if medline is not None else None

        title_el = art.find("ArticleTitle") if art is not None else None
        # itertext: .text stops at the first inline tag (<i>, <sup>, ...)
        title    = "".join(title_el.itertext()).strip() if title_el is not None else ""

        # Authors
        authors = []
        author_list = art.findall("AuthorList/Author") if art is not None else []
        for author in author_list:
            last  = author.findtext("LastName", "")
            first = author.findtext("ForeName", "") or author.findtext("Initials", "")
            if last:
                authors.append(f"{last} {first}".strip())
        authors_str = "; ".join(authors[:5]) + (" et al." if len(authors) > 5 else "")

        # Journal + year
        journal = art.findtext("Journal/Title", "") if art is not None else ""
        year_el = art.find("Journal/JournalIssue/PubDate/Year") if art is not None else None
        if year_el is None and art is not None:
            year_el = art.find("Journal/JournalIssue/PubDate/MedlineDate")
        year = (year_el.text or "")[:4] if year_el is not None else ""

        # IDs only from the article's own PubmedData (not from ReferenceList)
        doi = ""
        pmcid = ""
        pubmed_data = article.find("PubmedData")
        id_list = pubmed_data.find("ArticleIdList") if pubmed_data is not None else None
        for id_el in (id_list.findall("ArticleId") if id_list is not None else []):
            id_type = id_el.get("IdType")
            if id_type == "doi" and not doi:
                doi = (id_el.text or "").strip()
            elif id_type == "pmc" and not pmcid:
                pmcid = (id_el.text or "").strip()
        if pmcid and not pmcid.upper().startswith("PMC"):
            pmcid = f"PMC{pmcid}"

        # Abstract
        abstract_parts = art.findall("Abstract/AbstractText") if art is not None else []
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


# ── License helpers ───────────────────────────────────────────────────────────

#: Normalized license ids that represent an actual Creative Commons license.
CC_LICENSES = {
    "cc0",
    "cc-by", "cc-by-sa", "cc-by-nd",
    "cc-by-nc", "cc-by-nc-sa", "cc-by-nc-nd",
}

#: Columns added to papers_summary.csv for per-article license information.
LICENSE_FIELDS = ["license", "license_raw", "license_url", "license_source", "oa_status"]

_CC_CANONICAL = {
    "cc0":           "https://creativecommons.org/publicdomain/zero/1.0/",
    "cc-by":         "https://creativecommons.org/licenses/by/4.0/",
    "cc-by-sa":      "https://creativecommons.org/licenses/by-sa/4.0/",
    "cc-by-nd":      "https://creativecommons.org/licenses/by-nd/4.0/",
    "cc-by-nc":      "https://creativecommons.org/licenses/by-nc/4.0/",
    "cc-by-nc-sa":   "https://creativecommons.org/licenses/by-nc-sa/4.0/",
    "cc-by-nc-nd":   "https://creativecommons.org/licenses/by-nc-nd/4.0/",
}


def normalize_license(raw: str, url: str = "") -> str:
    """
    Map a license string or license URL to a short normalized id.

    Returns one of: cc0, cc-by, cc-by-sa, cc-by-nd, cc-by-nc, cc-by-nc-sa,
    cc-by-nc-nd, tdm (text-mining / fair-use only) or unknown.
    """
    text = f"{raw or ''} {url or ''}".strip().lower()
    if not text:
        return "unknown"

    # Public domain / CC0
    if any(k in text for k in ("publicdomain/zero", "cc0", "cc-zero", "public domain mark")):
        return "cc0"

    # Creative Commons – handles "CC BY-NC-ND" and ".../licenses/by-nc-nd/4.0/"
    tokens = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    m = re.search(r"(?:cc|licenses)-by(?:-(nc))?(?:-(sa|nd))?", tokens)
    if m:
        parts = ["by"]
        if m.group(1):
            parts.append("nc")
        if m.group(2):
            parts.append(m.group(2))
        return "cc-" + "-".join(parts)

    # Text-and-data-mining-only terms
    if "tdm" in tokens or "text-mining" in tokens or "text-and-data-mining" in tokens:
        return "tdm"

    return "unknown"


def _canonical_license_url(license_id: str) -> str:
    return _CC_CANONICAL.get(license_id, "")


def _normalize_pmcid(pmcid: str) -> str:
    pmcid = (pmcid or "").strip()
    if pmcid and not pmcid.upper().startswith("PMC"):
        pmcid = f"PMC{pmcid}"
    return pmcid


def _pmc_metadata_for_license(pmcid: str) -> dict | None:
    """Return PMC S3 metadata, probing consecutive versions until the first gap."""
    best = None
    for version in range(1, 6):
        meta = _fetch_pmc_metadata(pmcid, version)
        if meta is None:
            break
        best = meta
    return best


def _europepmc_record(pmcid: str) -> dict | None:
    url = (
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
        f"?query=PMCID:{quote(pmcid)}&resultType=core&format=json"
    )
    try:
        resp = requests.get(url, headers=HEADERS, timeout=30)
        if resp.status_code != 200:
            return None
        results = resp.json().get("resultList", {}).get("result", [])
        return results[0] if results else None
    except (requests.RequestException, ValueError) as exc:
        log.debug("    Europe PMC metadata fetch failed: %s", exc)
        return None


def license_from_europepmc(pmcid: str) -> dict | None:
    rec = _europepmc_record(_normalize_pmcid(pmcid))
    if not rec:
        return None
    raw = (rec.get("license") or "").strip()
    url = (rec.get("licenseUrl") or "").strip()
    lic = normalize_license(raw, url)
    is_oa = rec.get("isOpenAccess") == "Y"
    if is_oa:
        status = "open"
    elif lic == "tdm" or rec.get("inPMC") == "Y":
        status = "tdm"
    else:
        status = "unknown"
    return {
        "license": lic,
        "license_raw": raw or url,
        "license_url": url or _canonical_license_url(lic),
        "license_source": "europepmc",
        "oa_status": status,
    }


def license_from_pmc(pmcid: str) -> dict | None:
    """License from the PMC AWS S3 metadata JSON (falling back to Europe PMC)."""
    pmcid = _normalize_pmcid(pmcid)
    if not pmcid:
        return None

    meta = _pmc_metadata_for_license(pmcid)
    if meta is None:
        return license_from_europepmc(pmcid)

    code = (meta.get("license_code") or "").strip()
    lic = normalize_license(code)
    is_oa = bool(meta.get("is_pmc_openaccess"))
    is_manuscript = bool(meta.get("is_manuscript"))

    if lic == "unknown" and not code:
        alt = license_from_europepmc(pmcid)
        if alt and alt["license"] != "unknown":
            return alt

    if is_oa:
        status = "open"
    elif lic == "tdm" or is_manuscript:
        status = "tdm"
    else:
        status = "unknown"

    return {
        "license": lic,
        "license_raw": code,
        "license_url": _canonical_license_url(lic),
        "license_source": "pmc_s3",
        "oa_status": status,
    }


def license_from_crossref(doi: str) -> dict | None:
    """License from Crossref; keeps only Creative Commons entries (prefers VOR)."""
    if not doi:
        return None
    url = f"https://api.crossref.org/works/{quote(doi)}?mailto={CONTACT_EMAIL}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=30)
        if resp.status_code != 200:
            return None
        entries = resp.json().get("message", {}).get("license") or []
    except (requests.RequestException, ValueError) as exc:
        log.debug("    Crossref license fetch failed (%s): %s", doi, exc)
        return None

    cc, tdm = [], []
    for entry in entries:
        lic_url = (entry.get("URL") or "").strip()
        version = entry.get("content-version", "")
        lic = normalize_license(lic_url)
        if lic in CC_LICENSES:
            cc.append((version, lic, lic_url))
        elif lic == "tdm" or version == "tdm":
            tdm.append(lic_url)

    if cc:
        cc.sort(key=lambda x: 0 if x[0] == "vor" else 1)
        _version, lic, lic_url = cc[0]
        return {
            "license": lic,
            "license_raw": lic_url,
            "license_url": lic_url,
            "license_source": "crossref",
            "oa_status": "open",
        }
    if tdm:
        return {
            "license": "tdm",
            "license_raw": tdm[0] or "tdm",
            "license_url": tdm[0],
            "license_source": "crossref",
            "oa_status": "tdm",
        }
    return None


def license_from_openalex(doi: str) -> dict | None:
    """License from OpenAlex (best OA location), used as a DOI-only fallback."""
    if not doi:
        return None
    url = f"https://api.openalex.org/works/https://doi.org/{quote(doi)}?mailto={CONTACT_EMAIL}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=30)
        if resp.status_code != 200:
            return None
        work = resp.json()
    except (requests.RequestException, ValueError) as exc:
        log.debug("    OpenAlex license fetch failed (%s): %s", doi, exc)
        return None

    best = work.get("best_oa_location") or {}
    raw = (best.get("license") or work.get("license") or "").strip()
    lic = normalize_license(raw)
    if lic == "unknown":
        return None
    oa_status = (work.get("open_access") or {}).get("oa_status", "")
    status = "open" if oa_status in {"gold", "green", "hybrid", "bronze"} else "unknown"
    return {
        "license": lic,
        "license_raw": raw,
        "license_url": _canonical_license_url(lic),
        "license_source": "openalex",
        "oa_status": status,
    }


def resolve_license(record: dict) -> dict:
    """Resolve the license for one paper: PMC → Crossref → OpenAlex → unknown."""
    pmcid = record.get("pmcid", "")
    doi = (record.get("doi") or "").strip()

    pmc_result = license_from_pmc(pmcid) if pmcid else None
    if pmc_result and pmc_result["license"] != "unknown":
        return pmc_result

    if doi:
        doi_result = license_from_crossref(doi) or license_from_openalex(doi)
        if doi_result:
            return doi_result

    if pmc_result:
        return pmc_result

    return {
        "license": "unknown",
        "license_raw": "",
        "license_url": "",
        "license_source": "",
        "oa_status": "unknown",
    }


def load_license_cache() -> dict:
    if LICENSE_CACHE.exists():
        try:
            return json.loads(LICENSE_CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return {}


def save_license_cache(cache: dict) -> None:
    try:
        LICENSE_CACHE.write_text(
            json.dumps(cache, ensure_ascii=False), encoding="utf-8"
        )
    except OSError as exc:
        log.debug("Could not write license cache: %s", exc)


def enrich_licenses(records: list[dict], workers: int = 8) -> None:
    """Fill the license columns of *records* in place (uses the JSON cache)."""
    cache = load_license_cache()
    pending: list[dict] = []

    for record in records:
        pmid = record.get("pmid", "")
        cached = cache.get(pmid)
        if not record.get("license") and cached:
            record.update({k: cached.get(k, "") for k in LICENSE_FIELDS})
        if not record.get("license"):
            pending.append(record)

    if not pending:
        log.info("All licenses already known.")
        return

    log.info("Resolving licenses for %d/%d papers…", len(pending), len(records))

    def _work(rec: dict) -> dict:
        try:
            return resolve_license(rec)
        except Exception as exc:   # never let one paper abort the run
            log.debug("License resolution failed for PMID %s: %s", rec.get("pmid"), exc)
            return {k: "unknown" for k in ("license", "license_raw", "license_url",
                                           "license_source", "oa_status")}

    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_work, rec): rec for rec in pending}
        for fut in as_completed(futures):
            rec = futures[fut]
            rec.update(fut.result())
            cache[rec.get("pmid", "")] = {k: rec.get(k, "") for k in LICENSE_FIELDS}
            done += 1
            if done % 25 == 0:
                save_license_cache(cache)
                log.info("  %d/%d licensed", done, len(pending))

    save_license_cache(cache)


def _log_license_tally(records: list[dict]) -> None:
    tally: dict[str, int] = {}
    status: dict[str, int] = {}
    for record in records:
        lic = record.get("license", "")
        tally[lic] = tally.get(lic, 0) + 1
        st = record.get("oa_status", "")
        status[st] = status.get(st, 0) + 1
    log.info("License tally   : %s", dict(sorted(tally.items(), key=lambda kv: -kv[1])))
    log.info("OA status tally : %s", dict(sorted(status.items(), key=lambda kv: -kv[1])))
    unknown = sum(1 for r in records if r.get("license") == "unknown")
    log.info("Unknown licenses: %d/%d", unknown, len(records))


def backfill_licenses(path: Path = CSV_OUTPUT, workers: int = 8) -> None:
    """Add/refresh license columns in an existing summary CSV."""
    rows = read_csv_rows(path)
    if not rows:
        log.warning("No rows in %s – nothing to do.", path)
        return
    enrich_licenses(rows, workers=workers)
    write_csv(rows, path)
    _log_license_tally(rows)


# ── Metadata audit / repair ──────────────────────────────────────────────────

METADATA_FIELDS = ["title", "authors", "journal", "year", "doi", "pmcid", "abstract"]

DOWNSTREAM_FIELDS = [
    "downloaded", "filename", "converted",
    "gnps_task_ids", "gnps_methods", "MASSIVE",
    "gnps_jobs_downloaded_view_all_annotations_DB",
    "gnps_2_jobs_downloaded",
    "gnps_jobs_downloaded_download_clustered_spectra",
    "gnps_jobs_downloaded_workflow_view",
]


def fetch_all_metadata(pmids: list[str], batch_size: int = 200) -> dict[str, dict]:
    """Fetch PubMed metadata for all *pmids* in polite batches."""
    fetched: dict[str, dict] = {}
    for i in range(0, len(pmids), batch_size):
        batch = pmids[i : i + batch_size]
        fetched.update((r["pmid"], r) for r in fetch_metadata_batch(batch))
        time.sleep(0.4)
    return fetched


def _metadata_equal(field: str, stored: str, real: str) -> bool:
    stored = (stored or "").strip()
    real = (real or "").strip()
    if field == "pmcid":
        return _normalize_pmcid(stored) == _normalize_pmcid(real)
    return stored == real


def _remove_wrong_artifacts(pmid: str) -> list[str]:
    """Delete downloaded full text, markdown and job folder for *pmid*."""
    removed: list[str] = []
    for path in sorted(OUTPUT_DIR.glob(f"PMID{pmid}_*")):
        if path.is_file():
            path.unlink()
            removed.append(str(path))
    if MD_OUTPUT.exists():
        for path in sorted(MD_OUTPUT.glob(f"PMID{pmid}_*.md")):
            if path.is_file():
                path.unlink()
                removed.append(str(path))
    job_dir = GNPS_JOBS / pmid
    if job_dir.exists():
        shutil.rmtree(job_dir)
        removed.append(str(job_dir))
    return removed


def _reset_job_llm_rows(pmid: str) -> int:
    """Drop stale job_massive_llm.csv rows for *pmid*; return rows removed."""
    if not JOB_LLM_CSV.exists():
        return 0
    with JOB_LLM_CSV.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        fields = list(reader.fieldnames or [])
        rows = list(reader)
    kept = [r for r in rows if r.get("pmid") != pmid]
    removed = len(rows) - len(kept)
    if removed:
        with JOB_LLM_CSV.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields, restval="")
            writer.writeheader()
            writer.writerows(kept)
    return removed


def audit_or_repair_metadata(path: Path = CSV_OUTPUT, apply: bool = False) -> dict:
    """
    Compare all CSV rows against current PubMed metadata.

    With apply=True, update mismatched metadata, reset rows whose stored PMCID
    was wrong (wrong downloads, markdown, jobs, licenses) and drop stale LLM
    rows, so later stages can rebuild them from the correct article.
    """
    rows = read_csv_rows(path)
    if not rows:
        log.warning("No rows in %s – nothing to do.", path)
        return {}

    pmids = [r["pmid"] for r in rows]
    fetched = fetch_all_metadata(pmids)
    missing = [p for p in pmids if p not in fetched]

    field_counts: dict[str, int] = {}
    pmcid_fixed = 0
    wrong_pmcid_rows = 0
    removed_artifacts = 0
    removed_job_rows = 0
    cache = load_license_cache() if apply else {}
    cache_dirty = False

    for row in rows:
        pmid = row["pmid"]
        real = fetched.get(pmid)
        if not real:
            continue

        diffs = [f for f in METADATA_FIELDS
                 if not _metadata_equal(f, row.get(f, ""), real.get(f, ""))]

        for field in diffs:
            field_counts[field] = field_counts.get(field, 0) + 1

        if not apply or not diffs:
            continue

        stored_pmcid = _normalize_pmcid(row.get("pmcid", ""))
        real_pmcid = _normalize_pmcid(real.get("pmcid", ""))

        for field in diffs:
            row[field] = (real.get(field) or "").strip()

        if "pmcid" in diffs:
            pmcid_fixed += 1
            # Licenses may have come from the wrong PMC record.
            for field in LICENSE_FIELDS:
                row[field] = ""
            if cache.pop(pmid, None) is not None:
                cache_dirty = True
            if stored_pmcid and stored_pmcid != real_pmcid:
                wrong_pmcid_rows += 1
                removed_artifacts += len(_remove_wrong_artifacts(pmid))
                removed_job_rows += _reset_job_llm_rows(pmid)
                for field in DOWNSTREAM_FIELDS:
                    if field in row:
                        row[field] = ""

    if not apply:
        log.info("Metadata audit:")
        log.info("  rows checked     : %d (%d missing from PubMed: %s)",
                 len(rows), len(missing), ", ".join(missing) or "none")
        log.info("  field differences: %s",
                 dict(sorted(field_counts.items(), key=lambda kv: -kv[1])))
        return {"rows": len(rows), "missing": missing, "diffs": field_counts}

    write_csv(rows, path)
    if cache_dirty:
        save_license_cache(cache)
    log.info("Metadata repair:")
    log.info("  rows checked          : %d (%d missing: %s)",
             len(rows), len(missing), ", ".join(missing) or "none")
    log.info("  fields updated        : %s",
             dict(sorted(field_counts.items(), key=lambda kv: -kv[1])))
    log.info("  PMCIDs corrected      : %d (%d had wrong stored PMCID)",
             pmcid_fixed, wrong_pmcid_rows)
    log.info("  artifacts removed     : %d", removed_artifacts)
    log.info("  stale job_massive rows: %d", removed_job_rows)
    return {
        "rows": len(rows), "missing": missing, "diffs": field_counts,
        "pmcid_fixed": pmcid_fixed, "wrong_pmcid_rows": wrong_pmcid_rows,
        "removed_artifacts": removed_artifacts, "removed_job_rows": removed_job_rows,
    }


# ── CSV output ────────────────────────────────────────────────────────────────

CSV_FIELDS = [
    "pmid", "title", "authors", "journal", "year",
    "doi", "pmcid", "abstract",
    "downloaded", "filename", "PMID_cited",
    "license", "license_raw", "license_url", "license_source", "oa_status",
]
PIPE_SEP = " | "


def read_csv(path: Path) -> dict[str, dict]:
    """Rows of the summary CSV by PMID, empty on the first run."""
    if not path.exists():
        return {}
    with open(path, newline="", encoding="utf-8") as fh:
        return {row["pmid"]: row for row in csv.DictReader(fh)}


def read_csv_rows(path: Path) -> list[dict]:
    """Rows of the summary CSV as an ordered list."""
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--licenses-only", action="store_true",
        help="only (back)fill the license columns of papers_summary.csv",
    )
    parser.add_argument(
        "--audit-metadata", action="store_true",
        help="compare papers_summary.csv metadata with current PubMed",
    )
    parser.add_argument(
        "--repair-metadata", action="store_true",
        help="correct metadata and reset downloads for rows with wrong PMCIDs",
    )
    args = parser.parse_args()

    if args.audit_metadata:
        audit_or_repair_metadata(apply=False)
        return
    if args.repair_metadata:
        audit_or_repair_metadata(apply=True)
        return

    if args.licenses_only:
        backfill_licenses()
        return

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

    # 3. Resolve per-article licenses (skips rows that already have one)
    enrich_licenses(all_records)

    # 4. Download papers
    for idx, record in enumerate(all_records, 1):
        log.info("[%d/%d] PMID %s | %s", idx, len(all_records), record["pmid"], record["title"][:60])
        downloaded, filename = download_paper(record, OUTPUT_DIR)
        record["downloaded"] = "yes" if downloaded else "no"
        record["filename"]   = filename
        time.sleep(0.1)   # polite delay between downloads

    # 5. Write CSV
    write_csv(all_records, CSV_OUTPUT)
    _log_license_tally(all_records)

    # 6. Summary
    n_dl = sum(1 for r in all_records if r["downloaded"] == "yes")
    log.info("Done. %d / %d papers downloaded.", n_dl, len(all_records))
    log.info("Papers directory : %s", OUTPUT_DIR)
    log.info("CSV summary      : %s", CSV_OUTPUT)


if __name__ == "__main__":
    main()
