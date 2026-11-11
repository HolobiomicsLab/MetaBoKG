"""
Download GNPS job annotation results referenced in papers_summary.csv.

For every row that has one or more GNPS task IDs in the ``gnps_task_ids`` column
the script:

  1. Splits the pipe-separated ID list.
  2. Looks the task up on GNPS1 (status_json.jsp) and/or GNPS2 (/status +
     job_parameters.yaml) to find its server and workflow, and records the
     result in gnps_jobs_checked.csv (tasks listed there are not looked up
     again). Only molecular networking (MN) and FBMN jobs go further.
     Builds the download URL (POST for GNPS v1, GET for GNPS v2):
       • v1: /ProteoSAFe/DownloadResult?task=<id>&view=<view>, trying
             download_clustered_spectra first and falling back to
             view_all_annotations_DB if that view fails.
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
    python data_retriever/job_download.py --tasks-file data_retriever/gnps_tasks_to_download.txt
"""

import argparse
import csv
import shutil
import sys
import tarfile
import time
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import requests
import yaml
from tqdm import tqdm
from string import Template

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_CSV = Path(__file__).parent / "papers_summary.csv"
DEFAULT_OUTPUT_DIR = Path(__file__).parent / "gnps_jobs"
TMP_ARCHIVE_DIR = Path(__file__).parent / "tmp_zip"
# "1" = old GNPS (gnps.ucsd.edu), "2" = GNPS2 (gnps2.org),
# "auto" = look each task up on both servers and use the one that has it.
GNPS_VERSION_DEFAULT = "auto"

GNPS_V1_STATUS_URL = "https://gnps.ucsd.edu/ProteoSAFe/status_json.jsp"
GNPS_V2_STATUS_URL = "https://gnps2.org/status"
# GNPS2 queues archive creation (HTTP 202): poll every QUEUED_POLL seconds,
# give up after QUEUED_MAX_WAIT seconds.
QUEUED_POLL = 30
QUEUED_MAX_WAIT = 30 * 60


GNPS_V2_PARAMS_URL = "https://gnps2.org/resultfile"

# For GNPS v1 the views are tried in order: the first one that yields a usable
# archive wins, the next one is only attempted if the previous one failed.
GNPS_V1_VIEWS = ["download_clustered_spectra", "view_all_annotations_DB"]

# Only molecular networking (MN) and feature-based MN (FBMN) analysis jobs are
# downloaded; every other workflow (MassIVE submissions, NAP, MassQL, …) is
# recorded in the checked-jobs CSV and skipped.
NETWORK_WORKFLOWS = {
    1: {
        "METABOLOMICS-SNETS",
        "METABOLOMICS-SNETS-V2",
        "METABOLOMICS-SNETS-MZMINE",
        "METABOLOMICS-SNETS-ANNOTATED-PAIRS",
        "FEATURE-BASED-MOLECULAR-NETWORKING",
    },
    2: {
        "classical_networking_workflow",
        "feature_based_molecular_networking_workflow",
    },
}

# One row per task ID already looked up, so later runs do not query GNPS again.
DEFAULT_CHECKED_CSV = Path(__file__).parent / "gnps_jobs_checked.csv"
# broken=yes: the job's GNPS download is known to be broken; never fetch it.
CHECKED_FIELDS = [
    "task_id", "gnps_version", "workflow", "is_network", "downloaded", "broken", "checked_at",
]


@dataclass
class GNPSConfig:
    version: int
    views: list[str | None]
    base: str
    endpoint_template: Template
    http_method: str  # "get" or "post"
    task_param: str | None
    archive_format: str  # "zip" or "tar"

    def jobs_downloaded_col(self, view: str | None) -> str:
        """CSV column holding the per-task status for one view."""
        if self.version == 1:
            return f"gnps_jobs_downloaded_{view}"
        return "gnps_2_jobs_downloaded"


def build_gnps_config(version: int) -> GNPSConfig:
    if version == 1:
        base = "https://gnps.ucsd.edu/ProteoSAFe"
        return GNPSConfig(
            version=version,
            views=list(GNPS_V1_VIEWS),
            base=base,
            endpoint_template=Template(f"{base}/DownloadResult?task=$task_id&view=$view"),
            http_method="post",
            task_param=None,
            archive_format="zip",
        )
    if version == 2:
        base = "https://gnps2.org"
        return GNPSConfig(
            version=version,
            views=[None],
            base=base,
            endpoint_template=Template(f"{base}/taskzip"),
            http_method="get",
            task_param="task",
            archive_format="tar",
        )
    raise ValueError(f"Unsupported GNPS version: {version}")


def _v1_workflow(task_id: str) -> str | None:
    """Workflow name of a GNPS1 task, None if gnps.ucsd.edu does not know it.

    GNPS1 answers ``{error: "Invalid Task"}`` (HTTP 200, not JSON) for unknown IDs.
    """
    resp = requests.get(
        GNPS_V1_STATUS_URL, params={"task": task_id}, headers=HEADERS, timeout=60
    )
    try:
        return resp.json().get("workflow", "")
    except ValueError:
        return None


def _v2_workflow(task_id: str) -> str | None:
    """Workflow name of a GNPS2 task, None if gnps2.org does not know it.

    GNPS2 answers HTTP 500 on /status for unknown IDs; the workflow name is the
    ``workflowname`` key of the task's job_parameters.yaml.
    """
    resp = requests.get(
        GNPS_V2_STATUS_URL, params={"task": task_id}, headers=HEADERS, timeout=60
    )
    if resp.status_code != 200:
        return None
    resp = requests.get(
        GNPS_V2_PARAMS_URL,
        params={"task": task_id, "file": "job_parameters.yaml"},
        headers=HEADERS,
        timeout=60,
    )
    try:
        params = yaml.safe_load(resp.text) if resp.ok else None
    except yaml.YAMLError:
        params = None
    return (params or {}).get("workflowname", "") if isinstance(params, dict) else ""


def lookup_task(task_id: str, versions: list[int]) -> dict:
    """
    Find which GNPS server hosts ``task_id`` and which workflow it ran.

    Returns a checked-jobs row (see CHECKED_FIELDS). ``gnps_version`` is empty
    when no server in ``versions`` knows the task. Raises
    requests.RequestException on network errors, so the task is not recorded
    as checked and is retried on the next run.
    """
    getters = {1: _v1_workflow, 2: _v2_workflow}
    row = {"task_id": task_id, "gnps_version": "", "workflow": "", "is_network": "no",
           "downloaded": "no", "checked_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    for version in versions:
        workflow = getters[version](task_id)
        if workflow is not None:
            row["gnps_version"] = str(version)
            row["workflow"] = workflow
            row["is_network"] = "yes" if workflow in NETWORK_WORKFLOWS[version] else "no"
            break
    return row


def read_checked(path: Path) -> dict[str, dict]:
    """Load the checked-jobs CSV as {task_id: row}.

    ``is_network`` is recomputed from the workflow so that editing
    NETWORK_WORKFLOWS applies to tasks checked in earlier runs.
    """
    if not path.exists():
        return {}
    with path.open(newline="", encoding="utf-8") as fh:
        checked = {row["task_id"]: row for row in csv.DictReader(fh)}
    for row in checked.values():
        version = int(row["gnps_version"]) if row["gnps_version"] else None
        is_net = version is not None and row["workflow"] in NETWORK_WORKFLOWS[version]
        row["is_network"] = "yes" if is_net else "no"
    return checked


def _local_job_info(task_dir: Path) -> tuple[int, str] | None:
    """(gnps_version, workflow) read from a downloaded job folder, None if unknown.

    GNPS2 jobs carry job_parameters.yaml (``workflowname``, or ``name`` in
    workflowdisplay.yaml); GNPS1 jobs carry params.xml (``workflow`` parameter).
    GNPS2 is checked first because nf_to_proteosafe.py also writes a params.xml.
    """
    params_yaml = task_dir / "job_parameters.yaml"
    if params_yaml.exists():
        try:
            workflow = (yaml.safe_load(params_yaml.read_text()) or {}).get("workflowname")
            display = task_dir / "workflowdisplay.yaml"
            if not workflow and display.exists():
                workflow = (yaml.safe_load(display.read_text()) or {}).get("name")
        except yaml.YAMLError:
            workflow = None
        return 2, workflow or ""
    params_xml = task_dir / "params.xml"
    if params_xml.exists():
        try:
            root = ET.parse(params_xml).getroot()
        except ET.ParseError:
            return None  # empty / truncated params.xml: broken download
        for param in root.iter("parameter"):
            if param.get("name") == "workflow":
                return 1, (param.text or "").strip()
        return 1, ""
    return None


def register_downloaded_jobs(output_dir: Path, checked: dict[str, dict]) -> int:
    """
    Mark every job folder already in ``output_dir/<pmid>/<task_id>/`` as
    downloaded in ``checked``, reading its server and workflow from local files.

    Returns the number of rows added or updated.
    """
    changed = 0
    for task_dir in sorted(output_dir.glob("*/*/")):
        task_id = task_dir.name
        row = checked.get(task_id)
        if row is not None and row["downloaded"] == "yes":
            continue
        info = _local_job_info(task_dir)
        if info is None:
            continue
        version, workflow = info
        checked[task_id] = {
            "task_id": task_id,
            "gnps_version": str(version),
            "workflow": workflow,
            "is_network": "yes" if workflow in NETWORK_WORKFLOWS[version] else "no",
            "downloaded": "yes",
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        changed += 1
    return changed


def write_checked(path: Path, checked: dict[str, dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CHECKED_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(sorted(checked.values(), key=lambda r: r["task_id"]))
    tqdm.write(f"[CSV] Updated {path} ({len(checked)} checked jobs)")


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


def _safe_tar_filter(member: tarfile.TarInfo, dest: str) -> tarfile.TarInfo | None:
    """
    tarfile's "data" filter, but skip unsafe members instead of aborting.

    GNPS2 archives contain symlinks to absolute paths on the GNPS2 server
    (e.g. input_libraries/*.mgf); they are useless locally, so drop them.
    """
    try:
        return tarfile.data_filter(member, dest)
    except tarfile.FilterError:
        return None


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

    if dry_run:
        tqdm.write(
            f"  [DRY-RUN]  {http_method.upper()} {download_url}  → {task_dir}/"
        )
        return True 
    
    if (output_dir / 'params.xml').exists():
        tqdm.write(f"  [SKIP]  {task_id}  (params.xml already exists in {output_dir})")
        return True
    
    archive_suffix = ".zip" if archive_format == "zip" else ".tar"
    TMP_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    archive_path = TMP_ARCHIVE_DIR / f"{task_id}{archive_suffix}"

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

        # GNPS2 builds the tar on demand: it answers 202 ("Task download
        # queued. Refresh and try again in a little bit.") until it is ready.
        deadline = time.monotonic() + QUEUED_MAX_WAIT
        resp = request_func(download_url, **request_kwargs)
        while resp.status_code == 202 and time.monotonic() < deadline:
            resp.close()
            tqdm.write(f"  [WAIT]  {task_id}  archive queued, retrying in {QUEUED_POLL}s")
            time.sleep(QUEUED_POLL)
            resp = request_func(download_url, **request_kwargs)
        if resp.status_code != 200:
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
        if task_dir.exists():
            shutil.rmtree(task_dir)
        task_dir.mkdir(parents=True, exist_ok=True)
        if archive_format == "zip":
            with zipfile.ZipFile(archive_path, "r") as zf:
                zf.extractall(task_dir)
        else:
            with tarfile.open(archive_path, "r:*") as tf:
                tf.extractall(task_dir, filter=_safe_tar_filter)
        archive_path.unlink()
        tqdm.write(f"  [OK]    {task_id}  → {task_dir}")
        return True

    except (requests.RequestException, zipfile.BadZipFile, tarfile.TarError) as exc:
        tqdm.write(f"  [ERROR] {task_id}  {exc}")
        if archive_path.exists():
            archive_path.unlink()
        return False


def download_task_views(
    task_id: str,
    pmid_dir: Path,
    gnps_config: GNPSConfig,
    dry_run: bool = False,
) -> list[tuple[str, bool]]:
    """
    Try every configured view in order until one succeeds.

    For GNPS v1 this means ``download_clustered_spectra`` first and, only if it
    fails, ``view_all_annotations_DB``.

    Returns the list of (status_column, success) pairs that were actually
    attempted, so the caller can tell which view the archive on disk came from.
    """
    attempts: list[tuple[str, bool]] = []
    for view in gnps_config.views:
        dl_url = gnps_config.endpoint_template.substitute(task_id=task_id, view=view)
        request_params = None
        if gnps_config.task_param:
            request_params = {gnps_config.task_param: task_id}

        success = download_task(
            task_id,
            dl_url,
            pmid_dir,
            http_method=gnps_config.http_method,
            archive_format=gnps_config.archive_format,
            request_params=request_params,
            dry_run=dry_run,
        )
        attempts.append((gnps_config.jobs_downloaded_col(view), success))
        if success:
            if view is not None:
                tqdm.write(f"  [VIEW]  {task_id}  downloaded view={view}")
            break
        if view is not None and view != gnps_config.views[-1]:
            tqdm.write(f"  [NEXT]  {task_id}  view={view} failed, trying next view")
    return attempts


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
    gnps_version: str,
    dry_run: bool = False,
    delay: float = 0.5,
    max_workers: int = 4,
    only_task_ids: set[str] | None = None,
    force: bool = False,
    checked_csv: Path = DEFAULT_CHECKED_CSV,
) -> None:
    """
    Read papers_summary.csv, download GNPS job results, update the CSV.

    ``gnps_version`` is "1", "2" or "auto". Each task is first looked up (see
    ``lookup_task``) on the allowed server(s); only MN / FBMN jobs are then
    downloaded. Lookups are cached in ``checked_csv`` and reused on later runs.
    """

    if not csv_path.exists():
        print(f"[ERROR] CSV not found: {csv_path}", file=sys.stderr)
        sys.exit(1)

    versions = [1, 2] if gnps_version == "auto" else [int(gnps_version)]
    configs = {v: build_gnps_config(v) for v in versions}

    fieldnames, rows = read_csv(csv_path)

    # One status column per (version, view). The first view of each version is
    # its preferred one: a task marked "yes" there is not downloaded again.
    status_cols = [
        cfg.jobs_downloaded_col(view) for cfg in configs.values() for view in cfg.views
    ]
    preferred_cols = [cfg.jobs_downloaded_col(cfg.views[0]) for cfg in configs.values()]

    for col in status_cols:
        if col not in fieldnames:
            fieldnames.append(col)

    # Initialise per-row status lists from whatever is already in the CSV
    statuses: dict[str, list[list[str]]] = {
        col: [parse_task_statuses(row.get(col, "")) for row in rows]
        for col in status_cols
    }

    # Collect all (row_index, task_index, task_id, pmid) work items upfront.
    work_items: list[tuple[int, int, str, str]] = []
    for row_idx, row in enumerate(rows):
        raw_task_ids = row.get("gnps_task_ids", "").strip()
        pmid = row["pmid"]
        if not raw_task_ids:
            for col in status_cols:
                row.setdefault(col, "")
            continue
        task_ids = raw_task_ids.split(" | ")
        for id_idx, task_id in enumerate(task_ids):
            # Pad status lists so we can index by id_idx
            for col in status_cols:
                while len(statuses[col][row_idx]) <= id_idx:
                    statuses[col][row_idx].append("no")
            if only_task_ids is not None and task_id not in only_task_ids:
                continue
            work_items.append((row_idx, id_idx, task_id, pmid))

    ok_tasks = 0
    total_tasks = len(work_items)

    pending_items: list[tuple[int, int, str, str]] = []
    for row_idx, id_idx, task_id, pmid in work_items:
        if not force and any(
            statuses[col][row_idx][id_idx] == "yes" for col in preferred_cols
        ):
            tqdm.write(f"  [SKIP]  {task_id}  (already marked yes in CSV)")
            ok_tasks += 1
            continue
        pending_items.append((row_idx, id_idx, task_id, pmid))

    # Look up server + workflow once per unique task not already in checked_csv.
    checked = read_checked(checked_csv)
    registered = register_downloaded_jobs(output_dir, checked)
    if registered:
        tqdm.write(f"[INFO] {registered} job folder(s) in {output_dir} recorded as downloaded")
        write_checked(checked_csv, checked)
    # Delete a row from checked_csv to have that task looked up again.
    to_lookup = sorted({task_id for _, _, task_id, _ in pending_items} - checked.keys())
    if to_lookup:
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(lookup_task, t, versions): t for t in to_lookup}
            for fut in tqdm(as_completed(futures), total=len(futures), desc="Checking GNPS jobs"):
                try:
                    checked[futures[fut]] = fut.result()
                except requests.RequestException as exc:
                    tqdm.write(f"  [ERROR] {futures[fut]}  lookup failed: {exc}")
        # Lookups are real even in a dry run, so keep them.
        write_checked(checked_csv, checked)

    network_items = []
    for item in pending_items:
        info = checked.get(item[2])
        if info is None:
            continue  # lookup failed, retried next run
        if not info["gnps_version"]:
            tqdm.write(f"  [MISS]  {item[2]}  not found on GNPS{'/'.join(map(str, versions))}")
        elif info["is_network"] != "yes":
            tqdm.write(f"  [NOT-MN] {item[2]}  workflow={info['workflow'] or '?'}")
        elif info.get("broken") == "yes":
            tqdm.write(f"  [BROKEN] {item[2]}  marked broken in {checked_csv.name}, not fetched")
        elif info["downloaded"] == "yes" and not force:
            tqdm.write(f"  [SKIP]  {item[2]}  (already downloaded per {checked_csv.name})")
            ok_tasks += 1
        else:
            network_items.append(item)
    tqdm.write(f"\n{len(network_items)}/{len(pending_items)} pending task(s) are MN/FBMN jobs.")
    pending_items = network_items

    def _download_worker(
        item: tuple[int, int, str, str]
    ) -> tuple[int, int, str, list[tuple[str, bool]]]:
        row_idx, id_idx, task_id, pmid = item
        version = int(checked[task_id]["gnps_version"])
        attempts = download_task_views(
            task_id,
            output_dir / pmid,
            configs[version],
            dry_run=dry_run,
        )
        if not dry_run and delay > 0:
            time.sleep(delay)
        return row_idx, id_idx, task_id, attempts

    if pending_items:
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [executor.submit(_download_worker, item) for item in pending_items]
            with tqdm(total=len(futures), unit="task", desc="Downloading GNPS jobs") as pbar:
                for fut in as_completed(futures):
                    try:
                        row_idx, id_idx, task_id, attempts = fut.result()
                    except Exception as exc:  # defensive: ensure one failed future does not stop all
                        tqdm.write(f"  [ERROR] Worker failed: {exc}")
                        pbar.update(1)
                        continue

                    # Only the views we actually tried are updated; a view that
                    # was never attempted keeps its previous status.
                    for col, success in attempts:
                        statuses[col][row_idx][id_idx] = "yes" if success else "no"
                    if any(success for _, success in attempts):
                        ok_tasks += 1
                        if not dry_run:
                            checked[task_id]["downloaded"] = "yes"
                    pbar.set_postfix(task=task_id[:8])
                    pbar.update(1)

    # Write statuses back into rows
    for col in status_cols:
        for row_idx, row in enumerate(rows):
            row[col] = format_task_statuses(statuses[col][row_idx])

    # A dry run "succeeds" without downloading anything, so never persist it.
    if not dry_run:
        write_csv(csv_path, fieldnames, rows)
        write_checked(checked_csv, checked)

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
        choices=["1", "2", "auto"],
        default=GNPS_VERSION_DEFAULT,
        help=(
            "GNPS version: 1 for gnps.ucsd.edu, 2 for gnps2.org, auto to look "
            f"each task up on both (default: {GNPS_VERSION_DEFAULT})."
        ),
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
    parser.add_argument(
        "--tasks",
        nargs="+",
        default=None,
        metavar="TASK_ID",
        help="Only process these GNPS task IDs (default: all tasks in the CSV).",
    )
    parser.add_argument(
        "--tasks-file",
        type=Path,
        default=None,
        help="File with one GNPS task ID per line, added to --tasks.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-download even if the task is already marked yes in the CSV.",
    )
    parser.add_argument(
        "--checked-csv",
        type=Path,
        default=DEFAULT_CHECKED_CSV,
        help=(
            "CSV of task IDs already looked up (server, workflow, MN/FBMN or not, "
            f"downloaded); reused across runs (default: {DEFAULT_CHECKED_CSV})."
        ),
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    only_task_ids: set[str] | None = None
    if args.tasks:
        only_task_ids = set(args.tasks)
    if args.tasks_file:
        from_file = {
            line.strip()
            for line in args.tasks_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
        only_task_ids = (only_task_ids or set()) | from_file

    process_csv(
        csv_path=args.csv,
        output_dir=args.output_dir,
        gnps_version=args.gnps_version,
        dry_run=args.dry_run,
        delay=args.delay,
        max_workers=max(1, args.max_workers),
        only_task_ids=only_task_ids,
        force=args.force,
        checked_csv=args.checked_csv,
    )


if __name__ == "__main__":
    main()


# https://gnps.ucsd.edu/ProteoSAFe/result_json.jsp?task=8bcbb547ed734f88813ef84f13c7019c&view=view_metadata
