from pathlib import Path
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
from rapidfuzz import fuzz
from transformers import pipeline

# ── Pre-compile all patterns at module level ─────────────────────────────────

# Strict: full canonical URL with task=<hex32>
_RE_STRICT = re.compile(
    r'https?\s*://\s*gnps\s*\.\s*ucsd\s*\.\s*edu'
    r'\s*/\s*ProteoSAFe\s*/\s*status\.jsp\s*\?\s*task\s*=\s*([a-f0-9]{32})',
    re.IGNORECASE,
)

# "task" / "task id" / standalone "ID" followed by noisy separator then hex32.
# Covers: task=, task Z, task\_..., task /equals, ID =, ID \uFFFD, Task ID =
_RE_TASK_ID = re.compile(
    r'(?:task\s*(?:id)?\s*|(?<!\w)id\s*)'   # "task", "task id", or "ID"
    r'(?:[^\w\n]{0,20}|\\[_a-z]{0,5}\s*)'   # permissive separator (OCR noise, escapes…)
    r'([a-f0-9]{32})',
    re.IGNORECASE,
)

# gnps.ucsd.edu with per-character OCR noise, then hex32 within 300 chars on same/next lines
_RE_DOMAIN_NEAR = re.compile(
    r'g\s*[nN]\s*[pP]\s*[sS5]'
    r'\s*\.\s*[uU]\s*[cC]\s*[sS5]\s*[dD]'
    r'\s*\.\s*[eE]\s*[dD]\s*[uUvV]'
    r'[^\x00]{0,300}?([a-f0-9]{32})',
    re.IGNORECASE,
)

# Broad fuzzy-window candidate: any domain-like token followed within 300 chars by hex32.
# Used as input for rapidfuzz scoring — NOT as a direct match.
_RE_FUZZY_WINDOW = re.compile(
    r'g[a-z0-9\s]{0,4}\.?\s*[a-z0-9]{3,5}\s*\.\s*[a-z0-9]{2,4}'
    r'[^\x00]{0,300}?[a-f0-9]{32}',
    re.IGNORECASE,
)

_GNPS_DOMAIN = "gnps.ucsd.edu"
_HEX32_FULL = re.compile(r'^[a-f0-9]{32}$', re.IGNORECASE)
_HEX32_SEARCH = re.compile(r'[a-f0-9]{32}', re.IGNORECASE)

# ── LLM — lazy-loaded once across all files ───────────────────────────────────

_llm = None


def _get_llm():
    global _llm
    if _llm is None:
        _llm = pipeline(
            "text-generation",
            model="Qwen/Qwen3.5-0.8B",
            max_new_tokens=64,
            do_sample=False,
        )
    return _llm


def _extract_id_with_llm(context: str) -> str | None:
    """Ask the LLM to extract the 32-char GNPS task ID from a noisy context string."""
    prompt = (
        "Extract only the GNPS task ID from the following text. "
        "The task ID is exactly 32 hexadecimal characters (0-9, a-f). "
        "Reply with just the ID and nothing else.\n\n"
        f"Text: {context}\n\nTask ID:"
    )
    result = _get_llm()(prompt)[0]["generated_text"]
    # Only look at the model's answer, not the prompt echo
    after = result[len(prompt):]
    m = _HEX32_SEARCH.search(after)
    return m.group(0).lower() if m else None


# ── Detection functions — each returns list[tuple[context_str, raw_id_str]] ──

def regex_strict(doc: str) -> list[tuple[str, str]]:
    """Full canonical GNPS URL with task=<hex32>."""
    return [(m.group(0), m.group(1)) for m in _RE_STRICT.finditer(doc)]


def regex_task_id(doc: str) -> list[tuple[str, str]]:
    """'task [sep] hex32' or 'ID [sep] hex32' — tolerates OCR & Markdown noise."""
    return [(m.group(0), m.group(1)) for m in _RE_TASK_ID.finditer(doc)]


def regex_domain_near(doc: str) -> list[tuple[str, str]]:
    """gnps.ucsd.edu (with per-char OCR noise) followed within 300 chars by hex32."""
    return [(m.group(0), m.group(1)) for m in _RE_DOMAIN_NEAR.finditer(doc)]


def fuzzy_domain(doc: str) -> list[tuple[str, str]]:
    """
    Fuzzy fallback: extract candidate windows, score with rapidfuzz partial_ratio,
    keep those ≥ 60 % similar to 'gnps.ucsd.edu'.
    """
    results: list[tuple[str, str]] = []
    for m in _RE_FUZZY_WINDOW.finditer(doc):
        window = m.group(0)
        cleaned = re.sub(r'\s+', '', window)
        score = fuzz.partial_ratio(cleaned[:20].lower(), _GNPS_DOMAIN)
        if score >= 60:
            hex_match = _HEX32_SEARCH.search(window)
            if hex_match:
                results.append((window, hex_match.group(0)))
    return results


# Ordered pipeline: fastest / most precise first, fuzzy last
_METHODS = [regex_strict, regex_task_id, regex_domain_near, fuzzy_domain]


# ── Core per-file logic ───────────────────────────────────────────────────────

def find_gnps_id(md_path: Path) -> dict | None:
    """
    Run detection pipeline on a single markdown file.
    Returns a dict {filename, method, context, task_id} or None.
    """
    try:
        doc = md_path.read_text(errors="replace")
    except FileNotFoundError:
        return None

    for method in _METHODS:
        hits = method(doc)
        if not hits:
            continue

        context, raw_id = hits[0]  # take first hit from this method

        # If the regex group already captured a clean 32-char hex, no LLM needed
        if _HEX32_FULL.match(raw_id):
            task_id = raw_id.lower()
        else:
            # Context window found but ID is noisy — let the LLM clean it up
            task_id = _extract_id_with_llm(context)

        return {
            "filename": md_path.name,
            "method": method.__name__,
            "context": context,
            "task_id": task_id,
        }

    return None


# ── Orchestration ─────────────────────────────────────────────────────────────

def info(summary: Path, max_workers: int = 8) -> pd.DataFrame:
    df = pd.read_csv(summary)
    df = df[(df["converted"] == "yes") & (df["gnps_urls"].isnull())]

    md_paths = [
        folder / "papers_md" / (Path(row["filename"]).stem + ".md")
        for _, row in df.iterrows()
    ]

    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_to_path = {pool.submit(find_gnps_id, p): p for p in md_paths}
        for future in as_completed(future_to_path):
            result = future.result()
            if result:
                print(
                    f"{result['method']} | In {result['filename']} "
                    f"found task_id={result['task_id']}\n"
                    f"  context: {result['context'][:120]!r}\n"
                )
                results.append(result)

    return pd.DataFrame(results)


if __name__ == "__main__":
    folder = Path("data_retriever")
    path = folder / "papers_summary_FBMN.csv"
    info(path)
