"""
Download GNPS job annotation results referenced in papers_summary.csv.

For every row that has one or more GNPS task URLs in the ``gnps_urls`` column
the script:

  1. Splits the pipe-separated URL list.
  2. Builds the download URL (POST for GNPS v1, GET for GNPS v2):
       • v1: /ProteoSAFe/DownloadResult?view=view_all_annotations_DB&task=<id>
       • v2: /taskzip?task=<id>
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
import tarfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import requests
from tqdm import tqdm
from string import Template

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_CSV = Path(__file__).parent / "papers_summary.csv"
DEFAULT_OUTPUT_DIR = Path(__file__).parent / "gnps_jobs"
GNPS_VERSION_DEFAULT = 2  # Set to 1 for old GNPS, 2 for new GNPS (gnps2.org)


@dataclass
class GNPSConfig:
    version: int
    jobs_downloaded_col: str
    base: str
    endpoint_template: Template
    http_method: str  # "get" or "post"
    task_param: str | None
    archive_format: str  # "zip" or "tar"


def build_gnps_config(version: int) -> GNPSConfig:
    if version == 1:
        default_view = "view_all_annotations_DB"
        base = "https://gnps.ucsd.edu/ProteoSAFe"
        return GNPSConfig(
            version=version,
            jobs_downloaded_col=f"gnps_jobs_downloaded_{default_view}",
            base=base,
            endpoint_template=Template(
                f"{base}/DownloadResult?task=$task_id&view={default_view}"
            ),
            http_method="post",
            task_param=None,
            archive_format="zip",
        )
    if version == 2:
        base = "https://gnps2.org"
        return GNPSConfig(
            version=version,
            jobs_downloaded_col="gnps_2_jobs_downloaded",
            base=base,
            endpoint_template=Template(f"{base}/taskzip"),
            http_method="get",
            task_param="task",
            archive_format="tar",
        )
    raise ValueError(f"Unsupported GNPS version: {version}")


HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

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
    http_method: str,
    archive_format: str = "zip",
    request_params: dict | None = None,
    dry_run: bool = False,
) -> bool:
    """
    Download one GNPS job result as a zip (POST for GNPS v1, GET for GNPS v2) and extract it.

    Saves and extracts the zip to: <output_dir>/<task_id>/

    Returns True on success (including cache hit), False on failure.
    """
    task_dir = output_dir / task_id

    if task_dir.exists() and any(task_dir.iterdir()):
        tqdm.write(f"  [SKIP]  {task_id}  (already on disk)")
        return True

    if dry_run:
        tqdm.write(
            f"  [DRY-RUN]  {http_method.upper()} {download_url}  → {task_dir}/"
        )
        return True 
    
    if (output_dir / 'params.xml').exists():
        tqdm.write(f"  [SKIP]  {task_id}  (params.xml already exists in {output_dir})")
        return True
    
    archive_suffix = ".zip" if archive_format == "zip" else ".tar"
    archive_path = Path("data_retriever/tmp_zip") / f"{task_id}{archive_suffix}"

    try:
        request_kwargs = {
            "headers": HEADERS,
            "timeout": 200,
            "stream": True,
        }
        if http_method == "post":
            request_kwargs["data"] = {"entries": "", "query": ""}
            request_func = requests.post
        else:
            request_kwargs["params"] = request_params or {}
            request_func = requests.get

        
        resp = request_func(download_url, **request_kwargs)
        if resp.status_code != 200:
            #print(f'{download_url=}')
            tqdm.write(f"  [FAIL]  {task_id}  HTTP {resp.status_code}")
            return False
        
        output_dir.mkdir(parents=True, exist_ok=True)
        total = int(resp.headers.get("Content-Length", 0)) or None
        with tqdm(
            total=total,
            unit="B",
            unit_scale=True,
            unit_divisor=1024,
            desc=task_id[:12],
            leave=False,
        ) as bar:
            with open(archive_path, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=8192):
                    fh.write(chunk)
                    bar.update(len(chunk))

        tqdm.write(
            f"  [FILE]  {task_id}  {archive_path.stat().st_size / 1024:.1f} KB  extracting…"
        )
        task_dir.mkdir(parents=True, exist_ok=True)
        if archive_format == "zip":
            with zipfile.ZipFile(archive_path, "r") as zf:
                zf.extractall(task_dir)
        else:
            with tarfile.open(archive_path, "r:*") as tf:
                tf.extractall(task_dir)
        archive_path.unlink()
        tqdm.write(f"  [OK]    {task_id}  → {task_dir}")
        return True

    except (requests.RequestException, zipfile.BadZipFile, tarfile.TarError) as exc:
        tqdm.write(f"  [ERROR] {task_id}  {exc}")
        if archive_path.exists():
            archive_path.unlink()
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
    gnps_config: GNPSConfig,
    dry_run: bool = False,
    delay: float = 0.5,
    max_workers: int = 4,
) -> None:
    """Read papers_summary.csv, download GNPS job results, update the CSV."""

    if not csv_path.exists():
        print(f"[ERROR] CSV not found: {csv_path}", file=sys.stderr)
        sys.exit(1)

    fieldnames, rows = read_csv(csv_path)

    jobs_col = gnps_config.jobs_downloaded_col

    if jobs_col not in fieldnames:
        fieldnames.append(jobs_col)

    # Initialise per-row status lists from whatever is already in the CSV
    statuses_by_row: list[list[str]] = [
        parse_task_statuses(row.get(jobs_col, "")) for row in rows
    ]

    # Collect all (row_index, url_index, task_id, dl_url) work items upfront.
    # Failures at this stage are written as "error" directly into statuses_by_row.
    work_items: list[tuple[int, int, str, str, str]] = []
    for row_idx, row in enumerate(rows):
        raw_task_ids = row.get("gnps_task_ids", "").strip()
        pmid = row["pmid"]
        if not raw_task_ids:
            row.setdefault(jobs_col, "")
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

            dl_url = gnps_config.endpoint_template.substitute(task_id=task_id)
            # if not dl_url:
            #     tqdm.write(f"  [WARN]  Could not build download URL from: {url}")
            #     existing[id_idx] = "error:no_dl_url"
            #     continue

            work_items.append((row_idx, id_idx, task_id, dl_url, pmid))

    ok_tasks = 0
    total_tasks = len(work_items)

    pending_items: list[tuple[int, int, str, str, str]] = []
    for row_idx, id_idx, task_id, dl_url, pmid in work_items:
        existing = statuses_by_row[row_idx]
        if existing[id_idx] == "yes":
            tqdm.write(f"  [SKIP]  {task_id}  (already marked yes in CSV)")
            ok_tasks += 1
            continue
        pending_items.append((row_idx, id_idx, task_id, dl_url, pmid))

    def _download_worker(item: tuple[int, int, str, str, str]) -> tuple[int, int, str, bool]:
        row_idx, id_idx, task_id, dl_url, pmid = item
        request_params = None
        if gnps_config.task_param:
            request_params = {gnps_config.task_param: task_id}

        success = download_task(
            task_id,
            dl_url,
            output_dir / pmid,
            http_method=gnps_config.http_method,
            archive_format=gnps_config.archive_format,
            request_params=request_params,
            dry_run=dry_run,
        )
        if not dry_run and delay > 0:
            time.sleep(delay)
        return row_idx, id_idx, task_id, success

    if pending_items:
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [executor.submit(_download_worker, item) for item in pending_items]
            with tqdm(total=len(futures), unit="task", desc="Downloading GNPS jobs") as pbar:
                for fut in as_completed(futures):
                    try:
                        row_idx, id_idx, task_id, success = fut.result()
                    except Exception as exc:  # defensive: ensure one failed future does not stop all
                        tqdm.write(f"  [ERROR] Worker failed: {exc}")
                        pbar.update(1)
                        continue

                    statuses_by_row[row_idx][id_idx] = "yes" if success else "no"
                    if success:
                        ok_tasks += 1
                    pbar.set_postfix(task=task_id[:8])
                    pbar.update(1)

    # Write statuses back into rows
    for row_idx, row in enumerate(rows):
        row[jobs_col] = format_task_statuses(statuses_by_row[row_idx])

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
        "--gnps-version",
        type=int,
        choices=[1, 2],
        default=GNPS_VERSION_DEFAULT,
        help="GNPS version (1 for gnps.ucsd.edu, 2 for gnps2.org).",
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
    parser.add_argument(
        "--max-workers",
        type=int,
        default=4,
        help="Number of concurrent download workers (default: 4).",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    gnps_config = build_gnps_config(args.gnps_version)
    process_csv(
        csv_path=args.csv,
        output_dir=args.output_dir,
        gnps_config=gnps_config,
        dry_run=args.dry_run,
        delay=args.delay,
        max_workers=max(1, args.max_workers),
    )


if __name__ == "__main__":
    main()


# https://gnps.ucsd.edu/ProteoSAFe/result_json.jsp?task=8bcbb547ed734f88813ef84f13c7019c&view=view_metadata
