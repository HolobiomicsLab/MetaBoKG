import ftplib
import os
import sys
from tqdm import tqdm
import urllib.request
import json

# Add parent directory to path so we can import script.py
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mapping.script import process_file

FTP_HOST = "massive-ftp.ucsd.edu"
MASSIVE_API = "https://massive.ucsd.edu/ProteoSAFe/MassiveServlet"


def fetch_massive_catalog(dataset_id: str) -> dict:
    """Fetch dataset metadata from the MassIVE REST API.

    Calls ``https://massive.ucsd.edu/ProteoSAFe/MassiveServlet?task=massiveinformation&massiveid=<id>``
    and returns a flat dictionary with the keys ``title``, ``description``,
    ``species``, ``instrument`` and ``dataset_url``.  All values default to
    empty string when the API is unreachable or the field is absent.

    Args:
        dataset_id: The MassIVE / GNPS dataset accession (e.g. 'MSV000097301').

    Returns:
        dict with keys: id, title, description, species, instrument, dataset_url.
    """
    catalog: dict = {
        "id": dataset_id,
        "title": "",
        "description": "",
        "species": "",
        "instrument": "",
        "dataset_url": f"https://massive.ucsd.edu/ProteoSAFe/dataset.jsp?accession={dataset_id}",
    }

    url = f"{MASSIVE_API}?task=massiveinformation&massiveid={dataset_id}"
    try:
        print(f"Fetching MassIVE catalog for {dataset_id}...")
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
        data = json.loads(raw)

        # The API wraps results in a 'row' list (one element)
        row = data.get("row", [{}])
        info = row[0] if isinstance(row, list) and row else data

        catalog["title"] = info.get("title", "")
        catalog["description"] = info.get("description", "")

        # Species may be a list or a semicolon-separated string
        species_raw = info.get("species", "")
        if isinstance(species_raw, list):
            catalog["species"] = "; ".join(str(s) for s in species_raw)
        else:
            catalog["species"] = str(species_raw)

        instrument_raw = info.get("instrument", "")
        if isinstance(instrument_raw, list):
            catalog["instrument"] = "; ".join(str(i) for i in instrument_raw)
        else:
            catalog["instrument"] = str(instrument_raw)

    except Exception as exc:
        print(f"  [WARN] Could not fetch MassIVE catalog for {dataset_id}: {exc}")

    return catalog


def find_dataset_path(ftp: ftplib.FTP, dataset_id: str) -> str:
    """Discover the versioned path for a dataset on the MassIVE FTP server.

    The server organises datasets under version folders such as /v01, /v02 … /v09.
    This function lists the root directory and checks each version folder for the
    presence of *dataset_id*, returning the first match.

    Args:
        ftp: An already-connected and logged-in FTP instance.
        dataset_id: The GNPS dataset ID (e.g. 'MSV000097301').

    Returns:
        The full remote path (e.g. '/v09/MSV000097301').

    Raises:
        FileNotFoundError: If the dataset cannot be found in any version folder.
    """
    ftp.cwd("/")
    top_entries: list[str] = []
    ftp.retrlines("NLST", top_entries.append)

    # Only consider directories that look like version folders (v01, v02, …)
    version_dirs = sorted(
        [e for e in top_entries if e.lstrip("/").startswith("v")],
        reverse=True,  # check most-recent versions first
    )

    for vdir in version_dirs:
        try:
            ftp.cwd(f"/{vdir.lstrip('/')}")
            datasets: list[str] = []
            ftp.retrlines("NLST", datasets.append)
            # NLST may return full paths or just names depending on server config
            dataset_names = [d.split("/")[-1] for d in datasets]
            if dataset_id in dataset_names:
                path = f"/{vdir.lstrip('/')}/{dataset_id}"
                print(f"Found dataset at {path}")
                return path
        except ftplib.error_perm:
            continue

    raise FileNotFoundError(
        f"Dataset '{dataset_id}' not found in any version folder on {FTP_HOST}."
    )


def download_folder_ftp(dataset_id: str, folder_name: str, local_dir: str) -> list[str]:
    """Download a specific folder from GNPS MassIVE FTP server.

    Args:
        dataset_id: The GNPS dataset ID (e.g. 'MSV000097301')
        folder_name: The sub-folder to download (e.g. 'result')
        local_dir: Local directory where files will be saved

    Returns:
        List of local file paths that were downloaded.
    """
    print(f"Connecting to {FTP_HOST}...")
    ftp = ftplib.FTP(FTP_HOST)
    ftp.login()  # anonymous login

    dataset_path = find_dataset_path(ftp, dataset_id)
    remote_path = f"{dataset_path}/{folder_name}"

    print(f"Navigating to {remote_path}...")
    ftp.cwd(remote_path)

    # Create local directory
    os.makedirs(local_dir, exist_ok=True)

    # Get list of entries
    entries = []
    ftp.retrlines("LIST", entries.append)

    # Parse file names (skip directories)
    file_list = []
    for entry in entries:
        parts = entry.split()
        if len(parts) > 8 and not parts[0].startswith("d"):
            file_name = " ".join(parts[8:])
            file_list.append(file_name)

    if not file_list:
        print("No files found in the remote folder.")
        ftp.quit()
        return []

    # Download each file
    downloaded = []
    for file_name in tqdm(file_list, desc="Downloading files"):
        local_path = os.path.join(local_dir, file_name)
        with open(local_path, "wb") as f:
            ftp.retrbinary(f"RETR {file_name}", f.write)
        downloaded.append(local_path)

    ftp.quit()
    print(f"Downloaded {len(downloaded)} file(s) to {local_dir}")
    return downloaded


def download_and_map(dataset_id: str, folder_name: str = "result", local_dir: str | None = None) -> None:
    """Download files from GNPS/MassIVE and map them to RDF.

    For each downloaded file a ``download_url`` is reconstructed from the
    MassIVE FTP server address so that the ``source`` DataFrame produced by
    :func:`mzTab2_to_dfs` can carry a real ``dcat:downloadURL``.

    Catalog-level metadata (title, description, species, instrument) is
    fetched once from the MassIVE REST API and forwarded to
    :func:`process_file` as ``catalog_meta``.

    Args:
        dataset_id: The GNPS dataset ID (e.g. 'MSV000097301')
        folder_name: The sub-folder to download (default: 'result')
        local_dir: Local directory for downloaded files.
                   Defaults to './gnps_downloads/<dataset_id>/<folder_name>'
    """
    if local_dir is None:
        local_dir = os.path.join("gnps_downloads", dataset_id, folder_name)

    # Fetch catalog metadata once for the whole dataset.
    catalog_meta = fetch_massive_catalog(dataset_id)

    # Connect once to discover the versioned path so we can build FTP URLs.
    print(f"Connecting to {FTP_HOST} to locate dataset {dataset_id}...")
    ftp = ftplib.FTP(FTP_HOST)
    ftp.login()
    dataset_path = find_dataset_path(ftp, dataset_id)
    remote_folder = f"{dataset_path}/{folder_name}"
    ftp.quit()

    downloaded_files = download_folder_ftp(dataset_id, folder_name, local_dir)

    if not downloaded_files:
        print("Nothing to map.")
        return

    for file_path in downloaded_files:
        file_basename = os.path.basename(file_path)
        ftp_url = f"ftp://{FTP_HOST}{remote_folder}/{file_basename}"
        print(f"\nMapping {file_path}  (source URL: {ftp_url})...")
        try:
            process_file(file_path, dataset_id, download_url=ftp_url, catalog_meta=catalog_meta)
        except Exception as e:
            print(f"  [WARN] Could not map {file_path}: {e}")


if __name__ == "__main__":
    # Example: python -m mapping.downloader MSV000097301 result
    if len(sys.argv) < 2:
        print("Usage: python downloader.py <dataset_id> [folder_name] [local_dir]")
        sys.exit(1)

    _dataset_id = sys.argv[1]
    _folder_name = sys.argv[2] if len(sys.argv) > 2 else "result"
    _local_dir = sys.argv[3] if len(sys.argv) > 3 else None

    download_and_map(_dataset_id, _folder_name, _local_dir)
