"""
Download GNPS job annotation results referenced in papers_summary.csv.

For every row that has one or more GNPS task URLs in the ``gnps_urls`` column
the script:

  1. Splits the pipe-separated URL list.
  2. Builds the POST download URL:
       /ProteoSAFe/DownloadResult?view=view_all_annotations_DB&task=<id>
  3. Downloads the result zip and extracts it to:
       gnps_downloads/<task_id>/
  4. Updates (or adds) the column ``gnps_jobs_downloaded`` in the CSV with
     per-task status, pipe-separated:
       yes | no | …
     Tasks already marked ``yes`` in the CSV are NOT re-downloaded.

Usage:
    python data_retriever/job_download.py
    python data_retriever/job_download.py --csv path/to/papers_summary.csv
    python data_retriever/job_download.py --output-dir path/to/gnps_downloads
    python data_retriever/job_download.py --dry-run
"""

import argparse
import csv
import sys
import time
import zipfile
from pathlib import Path

import requests
from tqdm import tqdm
from string import Template

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_CSV = Path(__file__).parent / "papers_summary.csv"
DEFAULT_OUTPUT_DIR = Path(__file__).parent / "gnps_downloads"


GNPS_Version = 2  # Set to 1 for old GNPS, 2 for new GNPS (gnps2.org)
if GNPS_Version == 1:
    DEFAULT_VIEW = "view_all_annotations_DB"
    GNPS_JOBS_DOWNLOADED_COL = f"gnps_jobs_downloaded_{DEFAULT_VIEW}"
    GNPS_BASE = "https://gnps.ucsd.edu/ProteoSAFe"
    DOWNLOAD_ENDPOINT = Template(f"{GNPS_BASE}/DownloadResult?view={DEFAULT_VIEW}&task=$task_id")
elif GNPS_Version == 2:
    GNPS_JOBS_DOWNLOADED_COL = "gnps_2_jobs_downloaded"
    GNPS_BASE = "https://gnps2.org"
    DOWNLOAD_ENDPOINT = Template(f"{GNPS_BASE}/taskzip?task=$task_id")
else:
    raise ValueError(f"Unsupported GNPS_Version: {GNPS_Version}")


HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

# _RE_TASK_ID = re.compile(r"[?&]task=([0-9a-f]{32})", re.IGNORECASE)

# ---------------------------------------------------------------------------
# URL helpers
# ---------------------------------------------------------------------------


# def extract_task_id(url: str) -> Optional[str]:
#     """Return the 32-char hex task ID from a GNPS URL, or None."""
#     m = _RE_TASK_ID.search(url)
#     return m.group(1).lower() if m else None


# def build_download_url(task_id: str) -> str:
#     """
#     Build the GNPS DownloadResult zip POST URL.

#     Input:  https://gnps.ucsd.edu/ProteoSAFe/status.jsp?task=<id>
#     Output: https://gnps.ucsd.edu/ProteoSAFe/DownloadResult?view=view_all_annotations_DB&task=<id>

#     Returns None if no task ID can be extracted.
#     """
#     # stask_id = extract_task_id(gnps_url)
#     #if not task_id:
#     #    return None
#     #parsed = urlparse(gnps_url)
#     #params = parse_qs(parsed.query)
#     #views = params.get("view")
#     # view = views[0] if views else DEFAULT_VIEW
#     return DOWNLOAD_ENDPOINT.substitute(task_id=task_id)
#     #return f"{DOWNLOAD_ENDPOINT}?view={DEFAULT_VIEW}&task={task_id}"


# def parse_gnps_urls(raw: str) -> list[str]:
#     """Split a pipe-separated GNPS URL field into individual URLs."""
#     return [u for u in raw.split(" | ") if u]


# ---------------------------------------------------------------------------
# Per-task status helpers
# ---------------------------------------------------------------------------


def parse_task_statuses(raw: str) -> list[str]:
    """Parse the ``gnps_jobs_downloaded`` column into a list of 'yes'/'no' strings."""
    if not raw.strip():
        return []
    return [entry.strip() for entry in raw.split("|") if entry.strip()]


def format_task_statuses(statuses: list[str]) -> str:
    """Serialise a list of yes/no statuses back to the column string."""
    return " | ".join(statuses)


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------


def download_task(
    task_id: str,
    download_url: str,
    output_dir: Path,
    dry_run: bool = False,
) -> bool:
    """
    Download one GNPS job result as a zip via POST and extract it.

    POSTs to the DownloadResult endpoint, saves and extracts the zip to:
      <output_dir>/<task_id>/

    Returns True on success (including cache hit), False on failure.
    """
    task_dir = output_dir / task_id

    if task_dir.exists() and any(task_dir.iterdir()):
        tqdm.write(f"  [SKIP]  {task_id}  (already on disk)")
        return True

    if dry_run:
        tqdm.write(f"  [DRY-RUN]  POST {download_url}  → {task_dir}/")
        return True 
    
    if (output_dir / 'params.xml').exists():
        tqdm.write(f"  [SKIP]  {task_id}  (params.xml already exists in {output_dir})")
        return True

    try:
        post_data = {"entries": "", "query": ""}
        resp = requests.post(
            download_url,
            data=post_data,
            headers=HEADERS,
            timeout=200,
            stream=True,
        )
        if resp.status_code != 200:
            tqdm.write(f"  [FAIL]  {task_id}  HTTP {resp.status_code}")
            return False
        
        output_dir.mkdir(parents=True, exist_ok=True)
        zip_path = output_dir / f"{task_id}.zip"
        total = int(resp.headers.get("Content-Length", 0)) or None
        with tqdm(
            total=total,
            unit="B",
            unit_scale=True,
            unit_divisor=1024,
            desc=task_id[:12],
            leave=False,
        ) as bar:
            with open(zip_path, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=8192):
                    fh.write(chunk)
                    bar.update(len(chunk))

        tqdm.write(f"  [ZIP]   {task_id}  {zip_path.stat().st_size / 1024:.1f} KB  extracting…")
        task_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(task_dir)
        zip_path.unlink()
        tqdm.write(f"  [OK]    {task_id}  → {task_dir}")
        return True

    except (requests.RequestException, zipfile.BadZipFile) as exc:
        tqdm.write(f"  [ERROR] {task_id}  {exc}")
        if zip_path.exists():
            zip_path.unlink()
        return False


# ---------------------------------------------------------------------------
# CSV helpers
# ---------------------------------------------------------------------------


def _detect_delimiter(path: Path) -> str:
    """Detect whether the CSV is tab- or comma-separated by peeking at the header."""
    with path.open(newline="", encoding="utf-8") as fh:
        sample = fh.readline()
    return "\t" if "\t" in sample else ","


def read_csv(path: Path) -> tuple[list[str], list[dict]]:
    """Return (fieldnames, rows) from the summary CSV."""
    delimiter = _detect_delimiter(path)
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh, delimiter=delimiter)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)
    return fieldnames, rows


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    """Overwrite the summary CSV with updated rows."""
    delimiter = _detect_delimiter(path) if path.exists() else "\t"
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, delimiter=delimiter)
        writer.writeheader()
        writer.writerows(rows)
    tqdm.write(f"\n[CSV] Updated {path} ({len(rows)} rows)")


# ---------------------------------------------------------------------------
# Main logic
# ---------------------------------------------------------------------------


def process_csv(
    csv_path: Path,
    output_dir: Path,
    dry_run: bool = False,
    delay: float = 0.5,
) -> None:
    """Read papers_summary.csv, download GNPS job results, update the CSV."""

    if not csv_path.exists():
        print(f"[ERROR] CSV not found: {csv_path}", file=sys.stderr)
        sys.exit(1)

    fieldnames, rows = read_csv(csv_path)

    if GNPS_JOBS_DOWNLOADED_COL not in fieldnames:
        fieldnames.append(GNPS_JOBS_DOWNLOADED_COL)

    # Initialise per-row status lists from whatever is already in the CSV
    statuses_by_row: list[list[str]] = [
        parse_task_statuses(row.get(GNPS_JOBS_DOWNLOADED_COL, ""))
        for row in rows
    ]

    # Collect all (row_index, url_index, task_id, dl_url) work items upfront.
    # Failures at this stage are written as "error" directly into statuses_by_row.
    work_items: list[tuple[int, int, str, str, str]] = []
    for row_idx, row in enumerate(rows):
        raw_task_ids = row.get("gnps_task_ids", "").strip()
        pmid = row["pmid"]
        if not raw_task_ids:
            row.setdefault(GNPS_JOBS_DOWNLOADED_COL, "")
            continue
        task_ids = raw_task_ids.split(" | ")
        #if not urls:
        #    row.setdefault(GNPS_JOBS_DOWNLOADED_COL, "")
        #    continue
        existing = statuses_by_row[row_idx]
        for id_idx, task_id in enumerate(task_ids):
            # Pad status list so we can index by url_idx
            while len(existing) <= id_idx:
                existing.append("no")

            # task_id = id
            # if not task_id:
            #     tqdm.write(f"  [WARN]  Could not extract task ID from: {url}")
            #     existing[id_idx] = "error:no_task_id"
            #     continue

            #dl_url = build_download_url(task_id)
            dl_url = DOWNLOAD_ENDPOINT.substitute(task_id=task_id)
            # if not dl_url:
            #     tqdm.write(f"  [WARN]  Could not build download URL from: {url}")
            #     existing[id_idx] = "error:no_dl_url"
            #     continue

            work_items.append((row_idx, id_idx, task_id, dl_url,pmid))

    ok_tasks = 0
    total_tasks = len(work_items)

    with tqdm(work_items, unit="task", desc="Downloading GNPS jobs") as pbar:
        for row_idx, id_idx, task_id, dl_url, pmid in pbar:
            pbar.set_postfix(task=task_id[:8])

            existing = statuses_by_row[row_idx]

            if existing[id_idx] == "yes":
                tqdm.write(f"  [SKIP]  {task_id}  (already marked yes in CSV)")
                ok_tasks += 1
                continue

            success = download_task(task_id, dl_url, output_dir / pmid, dry_run=dry_run)
            existing[id_idx] = "yes" if success else "no"
            if success:
                ok_tasks += 1

            if not dry_run:
                time.sleep(delay)

    # Write statuses back into rows
    for row_idx, row in enumerate(rows):
        row[GNPS_JOBS_DOWNLOADED_COL] = format_task_statuses(statuses_by_row[row_idx])

    write_csv(csv_path, fieldnames, rows)

    label = "(dry-run) " if dry_run else ""
    tqdm.write(f"\n{label}Done.  {ok_tasks}/{total_tasks} task(s) downloaded successfully.")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download GNPS job annotation results listed in papers_summary.csv."
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=DEFAULT_CSV,
        help=f"Path to papers_summary.csv (default: {DEFAULT_CSV})",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Root folder for downloaded files (default: {DEFAULT_OUTPUT_DIR})",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.5,
        help="Seconds to wait between requests (default: 0.5)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be downloaded without actually downloading.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    process_csv(
        csv_path=args.csv,
        output_dir=args.output_dir,
        dry_run=args.dry_run,
        delay=args.delay,
    )


if __name__ == "__main__":
    main()
