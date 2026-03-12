"""
Script to find all mentions of MassIVE dataset identifiers, GNPS job links,
and Zenodo record IDs in PDF/TXT papers located in the data_retriever/papers/
directory.

Uses docling with ThreadedPdfPipelineOptions for fast PDF conversion.
Saves converted papers as markdown in data_retriever/papers_md/.
Updates data_retriever/papers_summary.csv with columns:
  - converted        : yes / no
  - massive_datasets : pipe-separated list of ALL unique MassIVE accessions found, or empty
  - gnps_urls        : pipe-separated list of ALL unique GNPS task URLs found, or empty
  - zenodo_ids       : pipe-separated list of ALL unique Zenodo record IDs found, or empty

Dependencies:
    pip install docling

Usage:
    python data_retriever/find_massive_gnps.py
    python data_retriever/find_massive_gnps.py --output results.json
    python data_retriever/find_massive_gnps.py --papers-dir /path/to/papers
    python data_retriever/find_massive_gnps.py --only-matches
    python data_retriever/find_massive_gnps.py --no-csv-update
"""

import re
import json
import argparse
import csv
import sys
from pathlib import Path
from dataclasses import dataclass, field, asdict
from typing import Optional

from docling.pipeline.threaded_standard_pdf_pipeline import ThreadedStandardPdfPipeline
from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
from docling.datamodel.base_models import ConversionStatus, InputFormat
from docling.datamodel.pipeline_options import ThreadedPdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption

# ---------------------------------------------------------------------------
# Regex patterns
# ---------------------------------------------------------------------------

# MassIVE dataset accession numbers: MSV followed by 9 digits
RE_MASSIVE_ACCESSION = re.compile(r"\bMSV\d{9}\b", re.IGNORECASE)

# MassIVE URLs (massive.ucsd.edu)
RE_MASSIVE_URL = re.compile(
    r"https?://massive\.ucsd\.edu[^\s\"'<>]*",
    re.IGNORECASE,
)

# Any mention of the word "MassIVE" / "MASSIVE" as a dataset name
RE_MASSIVE_WORD = re.compile(r"\bMassIVE\b|\bMASSIVE\b")

# GNPS job / task links  – GNPS task IDs are 32-char hex strings
# e.g. https://gnps.ucsd.edu/ProteoSAFe/status.jsp?task=abc123...
# or   https://gnps2.ucsd.edu/...
RE_GNPS_URL = re.compile(
    r"https?://gnps2?\.ucsd\.edu[^\s\"'<>]*",
    re.IGNORECASE,
)

# GNPS URL pattern tolerant of spaces injected by PDF text extraction.
#
# Handles two artefact levels:
#   • Word-level: "https://gnps.ucsd.edu/ ProteoSAFe/status.jsp?task = abc…"
#   • Char-level:  "https://gnps.ucsd. e d u / P r o t e o S A F e /…"
#
# Each character of the domain keywords (gnps, ucsd, edu) is written out with
# \s* between them so even character-level spaces are tolerated.
# After the domain, each URL character may be preceded by an optional space/tab
# (but not a newline) so the path/query can also have inserted spaces.
RE_GNPS_URL_SPACED = re.compile(
    r"h\s*t\s*t\s*p\s*s?\s*:\s*/\s*/\s*"
    r"g\s*n\s*p\s*s\s*2?\s*\.\s*u\s*c\s*s\s*d\s*\.\s*e\s*d\s*u"
    r"(?:[^\S\n]?[^\s\"'<>\n])*",
    re.IGNORECASE,
)

# Standalone GNPS task IDs (32 hex chars), sometimes written without a URL
RE_GNPS_TASK_ID = re.compile(r"\b[0-9a-f]{32}\b", re.IGNORECASE)

# Zenodo record IDs — three forms, each tolerant of spaces between characters
# injected by PDF text extraction:
#   1. https://doi.org/10.5281/zenodo.1234567       (DOI)
#      including spaced:  10 . 5 2 8 1 / z e n o d o . 1 7 2 4 3 8 4 9
#   2. https://zenodo.org/record/1234567             (direct record URL)
#   3. zenodo.1234567  or  zenodo. 17243849          (bare reference)
#
# Strategy: use a broad spaced pattern, then normalise + extract the numeric ID
# in the property reader rather than trying to capture groups through spaces.
RE_ZENODO = re.compile(
    r"(?:"
    # Form 1 – DOI: 10.5281/zenodo.<digits>  (spaces allowed anywhere)
    r"10\s*\.\s*5\s*2\s*8\s*1\s*/\s*z\s*e\s*n\s*o\s*d\s*o\s*\.\s*\d[\d\s]*"
    # Form 2 – zenodo.org URL
    r"|https?\s*://\s*z\s*e\s*n\s*o\s*d\s*o\s*\.\s*o\s*r\s*g\s*/\s*"
    r"(?:r\s*e\s*c\s*o\s*r\s*d|d\s*e\s*p\s*o\s*s\s*i\s*t)\s*/\s*\d[\d\s]*"
    # Form 3 – bare "zenodo.<digits>" (not preceded by / . or word char)
    r"|(?<![./\w])z\s*e\s*n\s*o\s*d\s*o\s*\.\s*\d[\d\s]*"
    r")",
    re.IGNORECASE,
)


def extract_zenodo_id(raw: str) -> Optional[str]:
    """
    From a raw Zenodo regex match (may contain spaces), extract just the
    numeric record ID (all digits, no spaces).  Returns ``None`` if no
    digits are found.
    """
    # Strip all whitespace first
    normalised = re.sub(r"\s+", "", raw)
    # The record ID is the last run of digits in the normalised string
    m = re.search(r"(\d+)\s*$", normalised)
    return m.group(1) if m else None

PATTERNS: dict[str, re.Pattern] = {
    "massive_accession": RE_MASSIVE_ACCESSION,
    "massive_url": RE_MASSIVE_URL,
    "massive_word": RE_MASSIVE_WORD,
    "gnps_url": RE_GNPS_URL,
    "gnps_url_spaced": RE_GNPS_URL_SPACED,
    "gnps_task_id": RE_GNPS_TASK_ID,
    "zenodo": RE_ZENODO,
}

CONTEXT_WINDOW = 120  # characters on each side of a match

# ---------------------------------------------------------------------------
# URL normalisation / cleaning helpers
# ---------------------------------------------------------------------------

# Lookahead to split concatenated URLs within a single regex match
# e.g. "https://gnps.../task=abc32charsandhttps://gnps.../task=def32chars"
_RE_GNPS_SPLIT = re.compile(r"(?=https?://gnps)", re.IGNORECASE)

# Trailing punctuation/decoration to strip from URLs without a task parameter
_RE_TRAILING_JUNK = re.compile(r"[)\].,;:\s]+$")

# HTML entity &amp; → &
_RE_AMP = re.compile(r"&amp;", re.IGNORECASE)


def _clean_single_gnps_url(url: str) -> Optional[str]:
    """
    Clean one already-whitespace-normalised GNPS URL.

    Rules:
    - A URL is **only kept** if it contains a ``task=`` parameter (after
      normalisation).  Bare-domain hits like ``https://gnps.ucsd.edu)`` are
      discarded (return ``None``).
    - When ``task=`` is found, keep at most 32 hex chars as the task value,
      which stops embedded prose like ``andthedataresultingfrom``.
    """
    task_m = re.search(r"([?&]task\s*=\s*)([0-9a-f]*)", url, re.IGNORECASE)
    if not task_m:
        return None  # no task parameter → discard

    prefix  = url[: task_m.start(2)]
    hex_val = task_m.group(2)[:32]
    return prefix + hex_val


def extract_gnps_urls_from_match(raw: str) -> list[str]:
    """
    From a single raw regex match (which may contain multiple concatenated GNPS
    URLs and PDF extraction artefacts), return a list of clean, canonical URLs.

    Only URLs that carry a ``task=`` parameter are returned; bare-domain hits
    are discarded.

    Processing steps:
    1. Strip whitespace injected by PDF extraction (including spaces inside URLs).
    2. Decode HTML entities (``&amp;`` → ``&``).
    3. Split on embedded ``https://gnps`` starts to separate concatenated URLs.
    4. For each fragment, require ``task=`` and truncate task ID to 32 hex chars.
    5. Discard entries without a task parameter.
    """
    # 1 & 2: normalise
    normalised = re.sub(r"\s+", "", raw)
    normalised = _RE_AMP.sub("&", normalised)

    # 3: split on embedded URL starts
    parts = _RE_GNPS_SPLIT.split(normalised)

    results: list[str] = []
    for part in parts:
        if not part:
            continue
        cleaned = _clean_single_gnps_url(part)
        if cleaned:
            results.append(cleaned)
    return results


def deduplicate_urls(urls: list[str]) -> list[str]:
    """
    Remove duplicate and prefix-duplicate URLs.

    A URL is a *prefix duplicate* if it is a proper prefix of another URL in
    the list (e.g. a partial task ID vs the full 32-char task ID).  We keep
    only the longer version.
    """
    # First pass: exact deduplication preserving order
    seen: set[str] = set()
    unique: list[str] = []
    for u in urls:
        key = u.lower()
        if key not in seen:
            seen.add(key)
            unique.append(u)

    # Second pass: drop any URL that is a strict prefix of another
    final: list[str] = []
    for u in unique:
        u_lower = u.lower()
        if not any(other.lower().startswith(u_lower) and other.lower() != u_lower
                   for other in unique):
            final.append(u)
    return final


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class Match:
    pattern_type: str
    matched_text: str
    context: str
    page: Optional[int]


@dataclass
class PaperResult:
    filename: str
    path: str
    converted: bool = False
    matches: list[Match] = field(default_factory=list)
    error: Optional[str] = None

    @property
    def has_matches(self) -> bool:
        return bool(self.matches)

    @property
    def all_massive_accessions(self) -> list[str]:
        """Return all unique MassIVE accessions found in the paper."""
        seen: set[str] = set()
        accessions: list[str] = []
        for m in self.matches:
            if m.pattern_type == "massive_accession":
                upper = m.matched_text.upper()
                if upper not in seen:
                    seen.add(upper)
                    accessions.append(upper)
        return accessions

    @property
    def massive_datasets_str(self) -> str:
        """Pipe-separated string of all unique MassIVE accessions (for CSV storage)."""
        return " | ".join(self.all_massive_accessions)

    # Keep backward-compatible alias
    @property
    def first_massive_accession(self) -> str:
        accessions = self.all_massive_accessions
        return accessions[0] if accessions else ""

    @property
    def all_gnps_urls(self) -> list[str]:
        """Return all unique, normalised GNPS URLs found in the paper."""
        raw_urls: list[str] = []
        for m in self.matches:
            if m.pattern_type in ("gnps_url", "gnps_url_spaced"):
                raw_urls.extend(extract_gnps_urls_from_match(m.matched_text))
        return deduplicate_urls(raw_urls)

    @property
    def gnps_urls_str(self) -> str:
        """Pipe-separated string of all unique GNPS task URLs (for CSV storage)."""
        return " | ".join(self.all_gnps_urls)

    @property
    def all_zenodo_ids(self) -> list[str]:
        """Return all unique Zenodo record IDs (numeric) found in the paper."""
        seen: set[str] = set()
        ids: list[str] = []
        for m in self.matches:
            if m.pattern_type == "zenodo":
                zid = extract_zenodo_id(m.matched_text)
                if zid and zid not in seen:
                    seen.add(zid)
                    ids.append(zid)
        return ids

    @property
    def zenodo_ids_str(self) -> str:
        """Pipe-separated string of all unique Zenodo record IDs (for CSV storage)."""
        return " | ".join(self.all_zenodo_ids)


# ---------------------------------------------------------------------------
# Docling helpers
# ---------------------------------------------------------------------------

def build_converter() -> DocumentConverter:
    """Build a docling DocumentConverter using ThreadedPdfPipelineOptions."""
    pipeline_options = ThreadedPdfPipelineOptions(
        accelerator_options=AcceleratorOptions(
            device=AcceleratorDevice.CUDA,
        ),
        ocr_batch_size=64,
        layout_batch_size=64,
        table_batch_size=4,
    )
    # Disable OCR and table structure analysis — we only need embedded text
    pipeline_options.do_ocr = False
    pipeline_options.do_table_structure = False

    converter = DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(
                pipeline_cls=ThreadedStandardPdfPipeline,
                pipeline_options=pipeline_options,
            )
        }
    )
    return converter


# ---------------------------------------------------------------------------
# Text search helpers
# ---------------------------------------------------------------------------

def get_context(text: str, match: re.Match, window: int = CONTEXT_WINDOW) -> str:
    """Return surrounding text of a regex match, with the match highlighted."""
    start = max(0, match.start() - window)
    end = min(len(text), match.end() + window)
    snippet = text[start:end].replace("\n", " ").strip()
    rel_start = match.start() - start
    rel_end = match.end() - start
    return snippet[:rel_start] + ">>>" + snippet[rel_start:rel_end] + "<<<" + snippet[rel_end:]


def search_text(text: str, page_num: Optional[int]) -> list[Match]:
    """Search a text block for all patterns; return deduplicated matches.

    For ``gnps_url`` / ``gnps_url_spaced`` matches the stored ``matched_text``
    is the *raw* string (may contain concatenated text/multiple URLs); the
    cleaning is performed lazily in ``PaperResult.all_gnps_urls``.
    """
    found: list[Match] = []
    for pattern_type, pattern in PATTERNS.items():
        for m in pattern.finditer(text):
            found.append(
                Match(
                    pattern_type=pattern_type,
                    matched_text=m.group(),
                    context=get_context(text, m),
                    page=page_num,
                )
            )
    # Deduplicate on (pattern_type, raw lowercase match text, page)
    seen: set[tuple] = set()
    unique: list[Match] = []
    for match in found:
        key = (match.pattern_type, match.matched_text.lower(), match.page)
        if key not in seen:
            seen.add(key)
            unique.append(match)

    # Deduplicate across gnps_url / gnps_url_spaced so we don't store the
    # same raw text twice under different pattern names.
    cross_seen: set[str] = set()
    cross_unique: list[Match] = []
    for match in unique:
        if match.pattern_type in ("gnps_url", "gnps_url_spaced"):
            raw_lower = match.matched_text.lower()
            if raw_lower in cross_seen:
                continue
            cross_seen.add(raw_lower)
        cross_unique.append(match)

    return cross_unique


# ---------------------------------------------------------------------------
# Per-paper processing
# ---------------------------------------------------------------------------

def process_pdf(pdf_path: Path, converter: Optional[DocumentConverter], md_dir: Path) -> PaperResult:
    """Convert a PDF with docling (or reuse existing markdown), then search for patterns."""
    result = PaperResult(filename=pdf_path.name, path=str(pdf_path))
    md_path = md_dir / (pdf_path.stem + ".md")

    try:
        if md_path.exists():
            # --- Reuse previously converted markdown ---
            result.converted = True
            md_content = md_path.read_text(encoding="utf-8")
            result.matches.extend(search_text(md_content, page_num=None))
        else:
            # --- Full docling conversion ---
            if converter is None:
                result.error = "Converter not initialised but markdown cache is missing."
                return result

            conv_result = converter.convert(str(pdf_path))

            if conv_result.status not in (
                ConversionStatus.SUCCESS,
                ConversionStatus.PARTIAL_SUCCESS,
            ):
                result.error = f"Conversion failed with status: {conv_result.status}"
                return result

            doc = conv_result.document
            result.converted = True

            # --- Save markdown ---
            md_content = doc.export_to_markdown()
            md_path.write_text(md_content, encoding="utf-8")

            # --- Search for patterns page by page ---
            for item, _level in doc.iterate_items():
                text = getattr(item, "text", None)
                if not text:
                    continue

                page_num: Optional[int] = None
                prov = getattr(item, "prov", None)
                if prov:
                    try:
                        page_num = prov[0].page_no
                    except (IndexError, AttributeError):
                        pass

                result.matches.extend(search_text(text, page_num))

    except Exception as exc:
        result.error = str(exc)

    return result


def process_txt(txt_path: Path, md_dir: Path) -> PaperResult:
    """Read a plain-text paper (or reuse existing markdown), and search patterns."""
    result = PaperResult(filename=txt_path.name, path=str(txt_path))
    md_path = md_dir / (txt_path.stem + ".md")
    try:
        if md_path.exists():
            # --- Reuse previously saved markdown ---
            text = md_path.read_text(encoding="utf-8", errors="replace")
        else:
            text = txt_path.read_text(encoding="utf-8", errors="replace")
            # Save as markdown (plain text, no conversion needed)
            md_path.write_text(text, encoding="utf-8")

        result.converted = True
        result.matches.extend(search_text(text, page_num=None))

    except Exception as exc:
        result.error = str(exc)

    return result


# ---------------------------------------------------------------------------
# CSV update helper
# ---------------------------------------------------------------------------

CSV_NEW_COLS = ["converted", "massive_datasets", "gnps_urls", "zenodo_ids"]


def update_csv(csv_path: Path, results: list[PaperResult]) -> None:
    """
    Read papers_summary.csv, add/update columns converted, massive_datasets,
    gnps_urls, zenodo_ids based on results keyed by filename, then overwrite
    the file.

    ``massive_datasets`` – all unique MassIVE accessions, " | "-separated.
    ``gnps_urls``        – all unique GNPS task URLs, " | "-separated.
                           Spaced/broken URLs are normalised before storage.
    ``zenodo_ids``       – all unique Zenodo record IDs (numeric), " | "-sep.
    """
    if not csv_path.exists():
        print(f"  [CSV] File not found, skipping update: {csv_path}", file=sys.stderr)
        return

    # Build lookup: filename -> PaperResult
    result_by_filename: dict[str, PaperResult] = {r.filename: r for r in results}

    rows: list[dict] = []
    with csv_path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        existing_fields: list[str] = list(reader.fieldnames or [])
        for row in reader:
            rows.append(row)

    # Determine final fieldnames (preserve existing order, append new cols).
    # Migrate legacy singular column names to plural if present.
    final_fields = list(existing_fields)
    for old, new in [("gnps_url", "gnps_urls"), ("massive_dataset", "massive_datasets")]:
        if old in final_fields and new not in final_fields:
            idx = final_fields.index(old)
            final_fields[idx] = new
            for row in rows:
                row[new] = row.pop(old, "")
    for col in CSV_NEW_COLS:
        if col not in final_fields:
            final_fields.append(col)

    # Patch rows
    for row in rows:
        fname = row.get("filename", "")
        res = result_by_filename.get(fname)
        if res is not None:
            row["converted"] = "yes" if res.converted else "no"
            row["massive_datasets"] = res.massive_datasets_str
            row["gnps_urls"] = res.gnps_urls_str
            row["zenodo_ids"] = res.zenodo_ids_str
        else:
            # Paper not processed this run — keep existing values or leave blank
            for col in CSV_NEW_COLS:
                row.setdefault(col, "")

    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=final_fields)
        writer.writeheader()
        writer.writerows(rows)

    print(f"  [CSV] Updated {csv_path} ({len(rows)} rows)")


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------

def print_summary(results: list[PaperResult]) -> None:
    papers_with_matches = [r for r in results if r.has_matches]
    papers_with_errors = [r for r in results if r.error]

    print(f"\n{'=' * 70}")
    print("SUMMARY")
    print(f"{'=' * 70}")
    print(f"Total papers scanned : {len(results)}")
    print(f"Papers converted     : {sum(1 for r in results if r.converted)}")
    print(f"Papers with matches  : {len(papers_with_matches)}")
    print(f"Papers with errors   : {len(papers_with_errors)}")

    if papers_with_matches:
        print(f"\n{'─' * 70}")
        print("PAPERS WITH MATCHES")
        print(f"{'─' * 70}")
        for result in papers_with_matches:
            print(f"\n📄  {result.filename}")
            by_type: dict[str, list[Match]] = {}
            for m in result.matches:
                by_type.setdefault(m.pattern_type, []).append(m)
            for ptype, matches in sorted(by_type.items()):
                print(f"  [{ptype}]  ({len(matches)} occurrence(s))")
                for match in matches:
                    page_str = f"p.{match.page:>3}" if match.page is not None else "p.???"
                    print(f"    • {page_str}  {match.matched_text}")
                    print(f"           …{match.context}…")

    if papers_with_errors:
        print(f"\n{'─' * 70}")
        print("PAPERS WITH ERRORS")
        print(f"{'─' * 70}")
        for result in papers_with_errors:
            print(f"  ✗  {result.filename}: {result.error}")

    print(f"\n{'=' * 70}\n")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Find MassIVE dataset mentions and GNPS job links in PDF/TXT papers."
    )
    parser.add_argument(
        "--papers-dir",
        type=Path,
        default=Path(__file__).parent / "papers",
        help="Directory containing PDF/TXT papers (default: papers/ next to this script).",
    )
    parser.add_argument(
        "--md-dir",
        type=Path,
        default=Path(__file__).parent / "papers_md",
        help="Directory to save converted Markdown files (default: papers_md/ next to this script).",
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=Path(__file__).parent / "papers_summary.csv",
        help="Path to papers_summary.csv to update (default: papers_summary.csv next to this script).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write JSON results.",
    )
    parser.add_argument(
        "--only-matches",
        action="store_true",
        help="Only include papers with at least one match in the output.",
    )
    parser.add_argument(
        "--no-csv-update",
        action="store_true",
        help="Skip updating papers_summary.csv.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    papers_dir: Path = args.papers_dir
    md_dir: Path = args.md_dir

    if not papers_dir.exists():
        raise FileNotFoundError(f"Papers directory not found: {papers_dir}")

    md_dir.mkdir(parents=True, exist_ok=True)

    pdf_files = sorted(papers_dir.glob("*.pdf"))
    txt_files = sorted(papers_dir.glob("*.txt"))
    all_files = pdf_files + txt_files

    if not all_files:
        print(f"No PDF or TXT files found in {papers_dir}")
        return

    print(f"Scanning directory : {papers_dir}")
    print(f"Markdown output    : {md_dir}")
    print(f"Found {len(pdf_files)} PDF file(s) and {len(txt_files)} TXT file(s).\n")

    results: list[PaperResult] = []

    # --- Process PDFs with docling ---
    if pdf_files:
        # Only initialise the (heavy) docling converter when at least one PDF
        # has not yet been converted to markdown.
        needs_conversion = [p for p in pdf_files if not (md_dir / (p.stem + ".md")).exists()]
        converter: Optional[DocumentConverter] = None
        if needs_conversion:
            print(
                f"Initialising docling converter for {len(needs_conversion)} uncached PDF(s)"
                " (may download model weights on first run)…"
            )
            converter = build_converter()
            print("Converter ready.\n")
        else:
            print("All PDFs already converted — reusing cached markdown.\n")

        for pdf_path in pdf_files:
            cached = (md_dir / (pdf_path.stem + ".md")).exists()
            label = "cached MD" if cached else "PDF"
            print(f"  Processing ({label}): {pdf_path.name} …", end=" ", flush=True)
            result = process_pdf(pdf_path, converter, md_dir)
            results.append(result)
            if result.error:
                print(f"ERROR – {result.error}")
            elif result.has_matches:
                status = "reused ✓" if cached else "converted ✓"
                print(f"{status}  |  {len(result.matches)} match(es) found")
            else:
                status = "reused ✓" if cached else "converted ✓"
                print(f"{status}  |  no matches")

    # --- Process TXT files ---
    for txt_path in txt_files:
        cached = (md_dir / (txt_path.stem + ".md")).exists()
        label = "cached MD" if cached else "TXT"
        print(f"  Processing ({label}): {txt_path.name} …", end=" ", flush=True)
        result = process_txt(txt_path, md_dir)
        results.append(result)
        if result.error:
            print(f"ERROR – {result.error}")
        elif result.has_matches:
            status = "reused ✓" if cached else "saved ✓"
            print(f"{status}  |  {len(result.matches)} match(es) found")
        else:
            status = "reused ✓" if cached else "saved ✓"
            print(f"{status}  |  no matches")

    if args.only_matches:
        results_to_report = [r for r in results if r.has_matches]
    else:
        results_to_report = results

    print_summary(results_to_report)

    # --- Update CSV ---
    if not args.no_csv_update:
        update_csv(args.csv, results)

    # --- Write JSON ---
    if args.output:
        output_data = [
            {
                "filename": r.filename,
                "path": r.path,
                "converted": r.converted,
                "massive_datasets": r.all_massive_accessions,
                "gnps_urls": r.all_gnps_urls,
                "zenodo_ids": r.all_zenodo_ids,
                "error": r.error,
                "matches": [asdict(m) for m in r.matches],
            }
            for r in results_to_report
        ]
        args.output.write_text(json.dumps(output_data, indent=2, ensure_ascii=False))
        print(f"JSON results written to: {args.output}\n")


if __name__ == "__main__":
    main()
