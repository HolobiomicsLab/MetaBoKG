"""
Link GNPS task IDs to MASSIVE accessions using paper-paragraph context + LLM.

For every row of papers_summary.csv with both a non-empty ``gnps_task_ids`` column
and a non-empty ``MASSIVE`` column, this script (only for task IDs marked
``downloaded=yes`` in gnps_jobs_checked.csv):

  1. Loads the converted markdown from ``papers_md/<filename stem>.md``.
  2. Extracts each blank-line-delimited paragraph that mentions at least one
     of the row's GNPS task IDs or MASSIVE accessions (OCR-tolerant search).
  3. Sends the IDs and matching paragraphs to ``gpt-4.1-mini`` via LiteLLM
     (JSON mode) asking which MASSIVE accession(s) each task ID belongs to.
  4. Writes one row per task ID to ``job_massive_llm.csv``:
        pmid, filename, task_id, massive_ids, reason

Usage:
    python data_retriever/link_massive_gnps_llm.py    # OPENAI_API_KEY from env or .env
    python data_retriever/link_massive_gnps_llm.py --limit 5
    python data_retriever/link_massive_gnps_llm.py --resume   # skip pairs already in --out
    python data_retriever/link_massive_gnps_llm.py --workers 4 --model gpt-4.1-mini
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from litellm import completion

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

HERE = Path(__file__).parent

DEFAULT_CSV    = HERE / "papers_summary.csv"
DEFAULT_MD_DIR = HERE / "papers_md"
DEFAULT_OUT    = HERE / "job_massive_llm.csv"
# Written by job_download.py; only tasks with downloaded=yes are linked.
DEFAULT_CHECKED = HERE / "gnps_jobs_checked.csv"

DEFAULT_MODEL  = "gpt-4.1-mini"

PIPE_SEP = " | "
ROW_SEP_RE = re.compile(r"\s*\|\s*")

# Markdown paragraph splitter: one or more blank lines.
PARAGRAPH_SPLIT_RE = re.compile(r"\n\s*\n")

# How many characters to cap paragraph context at, per paper, before sending
# to the LLM.  gpt-4.1-mini has plenty of context but we keep cost bounded.
MAX_CTX_CHARS = 60_000

# A paragraph that's longer than this gets truncated around the matched IDs.
MAX_PARAGRAPH_CHARS = 4_000

# When a paragraph mentions an ID, also include this many neighbour paragraphs
# on each side.  Necessary because docling's bullet/list output sometimes
# splits a single sentence ("…can be found at" / "https://…?task=…") across
# two paragraphs, leaving the ID-mentioning paragraph without the surrounding
# context that explains which dataset it refers to.
NEIGHBOUR_WINDOW = 1


# ---------------------------------------------------------------------------
# OCR-tolerant ID search
# ---------------------------------------------------------------------------

def _spaced_pattern(canonical: str) -> re.Pattern[str]:
    """
    Build a regex that matches ``canonical`` even if PDF text extraction has
    injected whitespace between characters (e.g. ``M S V 0 0 0 ...``).
    """
    parts = [re.escape(c) for c in canonical]
    return re.compile(r"\s*".join(parts), re.IGNORECASE)


def _compile_id_patterns(ids: list[str]) -> dict[str, re.Pattern[str]]:
    return {i: _spaced_pattern(i) for i in ids}


# ---------------------------------------------------------------------------
# Paragraph extraction
# ---------------------------------------------------------------------------

@dataclass
class ParagraphHit:
    text: str
    task_ids: list[str]   # canonical task IDs that appear in this paragraph
    massive_ids: list[str]


def _truncate_around_hits(
    paragraph: str,
    patterns: dict[str, re.Pattern[str]],
    max_chars: int,
) -> str:
    """If a paragraph is huge, keep a window around the leftmost/rightmost hits."""
    if len(paragraph) <= max_chars:
        return paragraph

    starts: list[int] = []
    ends: list[int] = []
    for pat in patterns.values():
        for m in pat.finditer(paragraph):
            starts.append(m.start())
            ends.append(m.end())
    if not starts:
        return paragraph[:max_chars]

    lo = max(0, min(starts) - 400)
    hi = min(len(paragraph), max(ends) + 400)
    if hi - lo > max_chars:
        # Centre on first hit
        c = (min(starts) + max(ends)) // 2
        lo = max(0, c - max_chars // 2)
        hi = min(len(paragraph), lo + max_chars)
    return ("…" if lo > 0 else "") + paragraph[lo:hi] + ("…" if hi < len(paragraph) else "")


def extract_paragraphs(
    md_text: str,
    task_ids: list[str],
    massive_ids: list[str],
) -> list[ParagraphHit]:
    """
    For each paragraph that mentions at least one ID, return a block consisting
    of that paragraph plus ``NEIGHBOUR_WINDOW`` neighbours on each side, with
    adjacent/overlapping blocks coalesced.  Each block reports which canonical
    IDs appear in the *full* coalesced text (not just the seed paragraph).
    """
    task_pats = _compile_id_patterns(task_ids)
    mass_pats = _compile_id_patterns(massive_ids)
    all_pats  = {**task_pats, **mass_pats}

    paragraphs = [p.strip() for p in PARAGRAPH_SPLIT_RE.split(md_text)]
    paragraphs = [p for p in paragraphs if p]
    if not paragraphs:
        return []

    # Which paragraphs contain at least one ID (seed indices)?
    seed_idx: list[int] = []
    for i, p in enumerate(paragraphs):
        if any(pat.search(p) for pat in all_pats.values()):
            seed_idx.append(i)
    if not seed_idx:
        return []

    # Expand each seed by ±NEIGHBOUR_WINDOW, then merge overlapping ranges.
    ranges: list[tuple[int, int]] = []
    for i in seed_idx:
        lo = max(0, i - NEIGHBOUR_WINDOW)
        hi = min(len(paragraphs) - 1, i + NEIGHBOUR_WINDOW)
        if ranges and lo <= ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], max(ranges[-1][1], hi))
        else:
            ranges.append((lo, hi))

    hits: list[ParagraphHit] = []
    for lo, hi in ranges:
        block = "\n\n".join(paragraphs[lo:hi + 1])
        found_tasks = [tid for tid, pat in task_pats.items() if pat.search(block)]
        found_mass  = [mid for mid, pat in mass_pats.items() if pat.search(block)]
        if not found_tasks and not found_mass:
            continue  # safety net; shouldn't happen given seed_idx construction
        hits.append(ParagraphHit(
            text=_truncate_around_hits(block, all_pats, MAX_PARAGRAPH_CHARS),
            task_ids=found_tasks,
            massive_ids=found_mass,
        ))
    return hits


# ---------------------------------------------------------------------------
# LLM prompt
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """You are a careful research assistant linking metabolomics data references.

You will be given:
  • A list of GNPS task IDs (each is a 32-character hex string identifying
    a GNPS molecular networking job).
  • A list of MASSIVE accessions (each starts with "MSV" followed by 9 digits,
    identifying a MASSIVE dataset).
  • Paragraphs extracted from a scientific paper that mention at least one
    of these IDs.

Your job: for each GNPS task ID, decide which MASSIVE accession(s) the job
analyses — i.e. which MASSIVE dataset(s) hold the raw mass-spectrometry data
that this GNPS job used as input. A job may correspond to 0, 1, or several
MASSIVE accessions. The same MASSIVE accession may be linked to many jobs.

Decide based ONLY on what the paragraphs say. Common cues:
  • An ID is described as the input dataset of a job ("data deposited at MSV…",
    "GNPS job for dataset MSV…", task ID cited next to MSV in methods/data
    availability).
  • Reuse of a public dataset for re-analysis.
  • If a job is clearly about a *different* dataset that is not in the
    provided MASSIVE list, leave its list empty.
  • If the paragraphs are ambiguous, prefer an empty list over a guess.

Return STRICT JSON with this shape and no extra commentary:
{
  "links": [
    {"task_id": "<32-hex>", "massive_ids": ["MSV000xxxxxx", ...], "reason": "<one short sentence citing paragraph evidence>"},
    ...
  ]
}
There must be exactly one entry per provided task_id, in the same order."""


def build_user_message(
    task_ids: list[str],
    massive_ids: list[str],
    hits: list[ParagraphHit],
    max_ctx_chars: int = MAX_CTX_CHARS,
) -> str:
    lines: list[str] = []
    lines.append("GNPS task IDs:")
    for t in task_ids:
        lines.append(f"  - {t}")
    lines.append("")
    lines.append("MASSIVE accessions:")
    for m in massive_ids:
        lines.append(f"  - {m}")
    lines.append("")
    lines.append(f"Paragraphs ({len(hits)} total, only those mentioning at least one ID):")
    lines.append("")

    used = 0
    for i, h in enumerate(hits, 1):
        tags = []
        if h.task_ids:    tags.append("tasks=" + ",".join(h.task_ids))
        if h.massive_ids: tags.append("mass="  + ",".join(h.massive_ids))
        header = f"--- Paragraph {i} [{'; '.join(tags)}] ---"
        block = f"{header}\n{h.text}\n"
        if used + len(block) > max_ctx_chars:
            lines.append(f"--- (truncated: {len(hits) - i + 1} more paragraph(s) omitted to fit context) ---")
            break
        lines.append(block)
        used += len(block)

    return "\n".join(lines)


@dataclass
class LinkResult:
    task_id: str
    massive_ids: list[str]
    reason: str


def call_llm(
    model: str,
    task_ids: list[str],
    massive_ids: list[str],
    hits: list[ParagraphHit],
    *,
    temperature: float = 0.0,
    max_tokens: int = 2000,
    max_ctx_chars: int = MAX_CTX_CHARS,
) -> tuple[list[LinkResult], Optional[str]]:
    """
    Call the LLM and return one LinkResult per task_id (in the input order).
    Returns ([...], None) on success, ([...empty...], err_msg) on failure.
    """
    if not hits:
        # No context — return empty answers; no point in calling the model.
        return ([LinkResult(t, [], "no paragraph mentioned this ID") for t in task_ids], None)

    user_msg = build_user_message(task_ids, massive_ids, hits, max_ctx_chars=max_ctx_chars)
    try:
        resp = completion(
            model=model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user",   "content": user_msg},
            ],
            response_format={"type": "json_object"},
            temperature=temperature,
            max_tokens=max_tokens,
        )
        raw = resp["choices"][0]["message"]["content"]
    except Exception as exc:
        return ([LinkResult(t, [], "") for t in task_ids], f"LLM call failed: {exc}")

    try:
        data = json.loads(raw)
        items = data.get("links", [])
    except (json.JSONDecodeError, AttributeError) as exc:
        return ([LinkResult(t, [], "") for t in task_ids], f"JSON parse failed: {exc} | raw={raw[:200]!r}")

    # Index by task_id for safety (LLM may reorder or skip).
    by_id: dict[str, dict] = {}
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("task_id"), str):
            by_id[item["task_id"].lower().strip()] = item

    valid_mass = {m.upper() for m in massive_ids}
    results: list[LinkResult] = []
    for t in task_ids:
        item = by_id.get(t.lower())
        if item is None:
            results.append(LinkResult(t, [], "missing from LLM output"))
            continue
        raw_mids = item.get("massive_ids") or []
        if not isinstance(raw_mids, list):
            raw_mids = []
        # Keep only MSV accessions that were in our input list.
        clean = []
        seen: set[str] = set()
        for mid in raw_mids:
            if not isinstance(mid, str):
                continue
            u = mid.upper().strip()
            if u in valid_mass and u not in seen:
                seen.add(u)
                clean.append(u)
        reason = item.get("reason") or ""
        if not isinstance(reason, str):
            reason = ""
        results.append(LinkResult(t, clean, reason.strip()))
    return (results, None)


# ---------------------------------------------------------------------------
# Per-paper processing
# ---------------------------------------------------------------------------

@dataclass
class PaperJob:
    pmid: str
    filename: str
    md_path: Path
    task_ids: list[str]
    massive_ids: list[str]


def _split_pipe(value: str) -> list[str]:
    if not value:
        return []
    return [p for p in (s.strip() for s in ROW_SEP_RE.split(value)) if p]


def load_downloaded_tasks(checked_path: Path) -> set[str]:
    """Task IDs marked downloaded=yes in gnps_jobs_checked.csv (lower-case)."""
    if not checked_path.exists():
        print(f"ERROR: {checked_path} not found (run job_download.py first).", file=sys.stderr)
        sys.exit(2)
    with checked_path.open(newline="", encoding="utf-8") as fh:
        return {
            r["task_id"].strip().lower()
            for r in csv.DictReader(fh)
            if (r.get("downloaded") or "").strip() == "yes"
        }


def gather_jobs(csv_path: Path, md_dir: Path, downloaded: set[str]) -> list[PaperJob]:
    jobs: list[PaperJob] = []
    with csv_path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            gids = [
                g for g in _split_pipe(row.get("gnps_task_ids", ""))
                if g.lower() in downloaded
            ]
            mids = [m.upper() for m in _split_pipe(row.get("MASSIVE", "")) if m.upper().startswith("MSV")]
            if not gids or not mids:
                continue
            fname = (row.get("filename") or "").strip()
            md = md_dir / (Path(fname).stem + ".md")
            jobs.append(PaperJob(
                pmid=(row.get("pmid") or "").strip(),
                filename=fname,
                md_path=md,
                task_ids=[g.lower() for g in gids],
                massive_ids=mids,
            ))
    return jobs


def process_paper(
    job: PaperJob,
    model: str,
) -> tuple[list[LinkResult], Optional[str]]:
    if not job.md_path.exists():
        return ([LinkResult(t, [], "") for t in job.task_ids], f"markdown missing: {job.md_path.name}")
    try:
        text = job.md_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return ([LinkResult(t, [], "") for t in job.task_ids], f"md read failed: {exc}")

    hits = extract_paragraphs(text, job.task_ids, job.massive_ids)
    results, err = call_llm(model, job.task_ids, job.massive_ids, hits)
    if err:
        return results, err

    # Fallback: any task ID still unlinked → retry with the entire paper as context.
    missing = [r.task_id for r in results if not r.massive_ids]
    if not missing:
        return results, None

    full_hit = ParagraphHit(text=text, task_ids=missing, massive_ids=job.massive_ids)
    retry_results, retry_err = call_llm(
        model, missing, job.massive_ids, [full_hit],
        max_ctx_chars=len(text) + 1000,
    )
    if retry_err:
        return results, retry_err

    retry_by_id = {r.task_id: r for r in retry_results}
    merged = [retry_by_id.get(r.task_id, r) if not r.massive_ids else r for r in results]
    return merged, None


# ---------------------------------------------------------------------------
# CSV writing
# ---------------------------------------------------------------------------

OUT_COLS = ["pmid", "filename", "task_id", "massive_ids", "reason", "error"]


def write_output(out_path: Path, rows: list[dict]) -> None:
    with out_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=OUT_COLS)
        writer.writeheader()
        writer.writerows(rows)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--csv",     type=Path, default=DEFAULT_CSV)
    p.add_argument("--md-dir",  type=Path, default=DEFAULT_MD_DIR)
    p.add_argument("--out",     type=Path, default=DEFAULT_OUT)
    p.add_argument("--checked-csv", type=Path, default=DEFAULT_CHECKED,
                   help="gnps_jobs_checked.csv; only tasks with downloaded=yes are "
                        "linked (default: %(default)s).")
    p.add_argument("--model",   type=str,  default=DEFAULT_MODEL)
    p.add_argument("--workers", type=int,  default=4,
                   help="Parallel LLM calls (default 4). Each call is one paper.")
    p.add_argument("--limit",   type=int,  default=None,
                   help="Only process the first N eligible papers (debug).")
    p.add_argument("--resume",  action="store_true",
                   help="Keep existing rows of --out without error and only process "
                        "(filename, task_id) pairs not already present; merge results.")
    return p.parse_args()


def load_existing(out_path: Path) -> list[dict]:
    """Return rows of a previous run that completed without error."""
    if not out_path.exists():
        return []
    with out_path.open(newline="", encoding="utf-8") as fh:
        return [r for r in csv.DictReader(fh) if not (r.get("error") or "").strip()]


def main() -> None:
    args = parse_args()

    load_dotenv()
    if not os.environ.get("OPENAI_API_KEY"):
        print("ERROR: OPENAI_API_KEY is not set (env or .env).", file=sys.stderr)
        sys.exit(2)

    downloaded = load_downloaded_tasks(args.checked_csv)
    jobs = gather_jobs(args.csv, args.md_dir, downloaded)

    out_rows: list[dict] = []
    if args.resume:
        out_rows = [r for r in load_existing(args.out) if r["task_id"].lower() in downloaded]
        done_pairs = {(r["filename"], r["task_id"].lower()) for r in out_rows}
        for j in jobs:
            j.task_ids = [t for t in j.task_ids if (j.filename, t) not in done_pairs]
        jobs = [j for j in jobs if j.task_ids]
        print(f"[resume] kept {len(out_rows)} existing row(s) from {args.out}")

    if args.limit:
        jobs = jobs[: args.limit]

    print(f"[plan] {len(jobs)} paper(s) with both gnps_task_ids and MASSIVE")
    print(f"[plan] model={args.model}  workers={args.workers}  out={args.out}")

    print_lock = threading.Lock()

    def _run(job: PaperJob) -> tuple[PaperJob, list[LinkResult], Optional[str]]:
        results, err = process_paper(job, args.model)
        return job, results, err

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(_run, j): j for j in jobs}
        done = 0
        for fut in as_completed(futures):
            job, results, err = fut.result()
            done += 1
            n_linked = sum(1 for r in results if r.massive_ids)
            with print_lock:
                if err:
                    print(f"  [{done}/{len(jobs)}] {job.filename} … ERROR – {err}")
                else:
                    print(f"  [{done}/{len(jobs)}] {job.filename} … {n_linked}/{len(results)} task(s) linked")
            for r in results:
                out_rows.append({
                    "pmid": job.pmid,
                    "filename": job.filename,
                    "task_id": r.task_id,
                    "massive_ids": PIPE_SEP.join(r.massive_ids),
                    "reason": r.reason,
                    "error": err or "",
                })

    write_output(args.out, out_rows)
    print(f"\n[csv] wrote {args.out} ({len(out_rows)} rows)")


if __name__ == "__main__":
    main()
