"""Download MetaboLights (MTBLS*) and Metabolomics Workbench (ST*/PR*) studies.

Usage (examples):
    python -m data_retriever.download_studies --tsv test/data/redu_metadata.tsv \
        --output-dir data_retriever/tmp_zip --limit 5

Notes:
- MetaboLights downloads use anonymous FTP: ftp.ebi.ac.uk/pub/databases/metabolights/studies/public/<MTBLSID>/
  If <MTBLSID>.zip is present, it is fetched; otherwise top-level files are downloaded.
- Metabolomics Workbench downloads use REST JSON: https://www.metabolomicsworkbench.org/rest/study/study_id/<ID>/mwtab
  The JSON response is saved directly (no zip downloads).
"""

from __future__ import annotations

import argparse
import ftplib
from pathlib import Path
from typing import Callable, List

import pandas as pd
import requests
from tqdm import tqdm


FTP_HOST = "ftp.ebi.ac.uk"
FTP_ROOT = "/pub/databases/metabolights/studies/public"
MW_BASE = "https://www.metabolomicsworkbench.org/rest/study/study_id"

def _ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path

def _status(tag: str, message: str) -> None:
    tqdm.write(f"  [{tag}]  {message}")


def download_metabolights_root_files(
    accession: str, dest_dir: Path, timeout: int = 300
) -> List[Path]:
    """Download only top-level files for a MetaboLights study into ``dest_dir``.

    Subdirectories in the FTP root of the study (e.g. FILES/, HASHES/) are
    skipped.
    """

    downloaded: List[Path] = []

    ftp = ftplib.FTP(host=FTP_HOST, timeout=timeout)
    try:
        ftp.login()
        ftp.cwd(f"{FTP_ROOT}/{accession}")
        for name in ftp.nlst():
            if name in (".", ".."):
                continue

            # Skip directories (ftp.size raises on directories)
            try:
                ftp.size(name)
            except Exception:
                _status("SKIP", f"{accession}/{name} (directory)")
                continue

            local_path = dest_dir / name
            with local_path.open("wb") as fh:
                ftp.retrbinary(f"RETR {name}", fh.write)
            downloaded.append(local_path)
    except ftplib.all_errors as exc:
        _status("ERROR", f"{accession} FTP download failed ({exc})")
    finally:
        try:
            ftp.quit()
        except Exception:
            ftp.close()

    return downloaded


def download_workbench_study(
    accession: str, dest_dir: Path, timeout: int = 300
) -> Path | None:
    """Download a Metabolomics Workbench study as JSON (mwtab endpoint)."""

    mwtab_url = f"{MW_BASE}/{accession}/mwtab"
    json_path = dest_dir / f"{accession}.json"

    try:
        with requests.get(mwtab_url, timeout=timeout) as resp:
            content = resp.content
            if not content:
                _status("ERROR", f"{accession} mwtab empty response")
                return None
                #raise ValueError("Empty response")
            json_path.write_bytes(content)
            return json_path
    except (requests.RequestException) as exc:
        _status("ERROR", f"{accession} mwtab fetch failed ({exc})")
        return None


def process_accessions(
    tsv_path: Path, output_dir: Path, limit: int | None = None, summary_csv: Path | None = None
) -> None:
    df = pd.read_csv(tsv_path, sep="\t", na_values="missing value")

    mtbls_root = _ensure_dir(output_dir / "mtbls_study")
    mw_root = _ensure_dir(output_dir / "mw_study")

    summary_records: List[dict[str, str]] = []
    processed = 0

    repos: list[tuple[str, Path, Callable]] = [
        ("MTBLS", mtbls_root, download_metabolights_root_files),
        ("MW", mw_root, download_workbench_study),
    ]

    studies = df[df['ATTRIBUTE_DatasetAccession'].str.startswith(('MTBLS','ST'))]['ATTRIBUTE_DatasetAccession'].unique()

    for study in tqdm(studies):
        if limit is not None and processed >= limit:
            break

        if study.startswith("MTBLS"):
            repo_code, root, downloader = repos[0]
        elif study.startswith("ST"):
            repo_code, root, downloader = repos[1]
        else:
            _status("SKIP", f"{study} (unrecognized repository)")
            continue

        dest_dir = root / study
        if dest_dir.exists():
            _status("SKIP", f"{study} (already downloaded)")
            downloaded_flag = True
        else:
            tqdm.write(f"Downloading {repo_code} study {study}")
            _ensure_dir(dest_dir)
            result = downloader(study, dest_dir)
            downloaded_flag = bool(result)
            if not downloaded_flag:
                msg = "no files downloaded" if repo_code == "MTBLS" else "failed to fetch"
                _status("WARN", f"{study} {msg}")

        summary_records.append(
            {
                "repository": repo_code,
                "study_id": study,
                "downloaded": "yes" if downloaded_flag else "no",
            }
        )
        processed += 1

    csv_path = summary_csv or (output_dir / "download_summary.csv")
    _ensure_dir(csv_path.parent)
    pd.DataFrame(summary_records, columns=["repository", "study_id", "downloaded"]).to_csv(
        csv_path, index=False
    )
    _status("CSV", f"Saved download summary to {csv_path}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tsv",
        type=Path,
        default=Path("test/data/redu_metadata.tsv"),
        help="Path to TSV file containing ATTRIBUTE_DatasetAccession column",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data_retriever"),
        help="Destination directory for downloaded studies (roots mtbls_study/ and mw_study/ are created inside)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of accessions to process (combined across sources)",
    )
    return parser


def main(argv: List[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    process_accessions(tsv_path=args.tsv, output_dir=args.output_dir, limit=args.limit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
