import asyncio
import logging
import os
import time
from pathlib import Path
from string import Template

import httpx
from opencode_ai import AsyncOpencode, DefaultAsyncHttpxClient
from opencode_ai.types import (
    TextPart,
    StepStartPart,
    StepFinishPart,
    ToolPart,
    FilePart,
    SnapshotPart,
)
from opencode_ai.types.event_list_response import (
    EventMessagePartUpdated,
    EventFileEdited,
    EventSessionError,
)
import json

# Paths are relative to the project root: that is the cwd of the opencode
# server on the host, and /work in the per-capsule containers, where this
# package is bind-mounted under the very same name. Deriving them from this
# file means renaming the package does not break either side.
PKG = Path(Path(__file__).resolve().parent.name)
CAPSULE_DIR = PKG / "capsules"
SUMMARY_FILE = PKG / "summary.md"
BASE_MATCHING_FILE = PKG / "base_matching.py"
FULL_MATCHING_FILE = PKG / "full_matching.py"
# A single opencode server handled 100 concurrent sessions at the same
# throughput as 40 in benchmarks, so 50 workers do not need sharding. Extra
# servers are supported anyway (RECON_PORTS) for headroom: workers are split
# evenly across them, so each server carries MAX_WORKERS / len(ports) sessions.
MAX_WORKERS = int(os.environ.get("RECON_WORKERS", "8"))
# One agent run, end to end: session.chat only returns when the whole loop ends,
# so this must cover the slowest run under full load, not the average one.
CHAT_TIMEOUT = float(os.environ.get("RECON_CHAT_TIMEOUT", "900"))
SUMMARY_TIMEOUT = float(os.environ.get("RECON_SUMMARY_TIMEOUT", "1800"))
MODEL_ID = os.environ.get("RECON_MODEL", "deepseek-v4-flash")
PROVIDER_ID = os.environ.get("RECON_PROVIDER", "deepseek")
# Comma-separated ports, one per `opencode serve --port <n>` already running.
PORTS = [p.strip() for p in os.environ.get("RECON_PORTS", "54321").split(",") if p.strip()]
HOST = os.environ.get("RECON_HOST", "localhost")
BASE_URLS = [f"http://{HOST}:{p}" for p in PORTS]
# Docker mode: one container per capsule, each with its own opencode server.
# RECON_CAPSULE pins the run to that single capsule and RECON_MODE keeps the
# summary out of it — it needs every report, so it runs once, on its own.
ONLY_CAPSULE = os.environ.get("RECON_CAPSULE", "").strip()
MODE = os.environ.get("RECON_MODE", "all")  # all | capsules | summary

USAGE = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0, "cost": 0.0}
# Wall time of each capsule agent that actually ran (skipped capsules excluded),
# measured from the moment it takes a worker slot, so queue waiting is not
# charged to the agent.
CAPSULE_TIMES: list[float] = []
SUMMARY_TIME = 0.0

### Single server (default):
###   opencode serve --port 54321
### Sharded across 4 servers, started from the project root:
###   for p in 54321 54322 54323 54324; do opencode serve --port $p & done
###   RECON_PORTS=54321,54322,54323,54324 uv run ${PKG}/agent.py
### One container per capsule (server + agent inside each), all at once:
###   uv run ${PKG}/run_docker.py
prompt_recon = Template("""
# Filename reconciliation — capsule `${pmid}_${task_id}`

A GNPS job ran on a set of mzML/mzXML files. The ReDU metadata table lists the
files of the MassIVE repositories that job drew from. Decide whether the job's
filenames can be matched to the metadata filenames, and write a report.

Everything you need is already in this prompt: the two tables and the paper are
inlined below in full. There is nothing to look up, no schema to discover and no
sampling step — do **not** read, list or search any file, and do not run any
shell command or script. Work directly from the text below and write the report
in one go.

## The source table (`mzml`)

A single column, `mzml`, already deduplicated: one row per file the job used.
Its data-row count *is* `n_source`.

```csv
$source
```

## The metadata table

Two columns, `ATTRIBUTE_DatasetAccession` (the MassIVE repository id) and
`filename` (full path, e.g.
`f.ccms_peak/mzXML/UK_P1-A-01_P1-A-1_01_7140.mzXML`).
Filenames are unique only *within* a repository, so when the table spans several
accessions the same basename can appear on several rows. Always reduce to
distinct basenames before counting or comparing.

```csv
$metadata
```

## The source paper

$paper

## Matching

Filenames match on their **basename**. The metadata `filename` carries a path
prefix (`f.ccms_peak/.../`) that the source `mzml` does not, so strip it and
compare the last path segment. Compare the two sides as sets of distinct
basenames.

When basenames do not line up directly, the difference is almost always one of:
case or file extension, a trailing `_NN` replicate/injection token, a trailing
scan/batch token, or a systematic typo in one token. Apply one normalisation at
a time, strictest first, and stop at the first that resolves the names — never
stack normalisations to force a match.

Use the paper for the naming convention and for which samples were actually
run: it usually explains a prefix, a renaming, or a set of files the job left
out.

## The numbers

All three counts are **distinct basenames**, written as plain integers: no
thousands separators, no `~`, no ranges, no percentages.

- `n_metadata` — distinct basenames in the metadata `filename` column.
- `n_source` — distinct `mzml` entries, i.e. the data rows of the source table.
- `n_matched` — how many of those `n_source` basenames are matched by the
  **single** strategy named in `why`, counted exactly, never estimated. If you
  recommend a looser normalisation, count what that normalisation matches.
  `n_matched` <= `n_source`.

`reconcilable` follows mechanically:
`Yes` if `n_matched == n_source`, `Partial` if `0 < n_matched < n_source`,
`No` if `n_matched == 0`.

## The label (`why`)

Pick the **first** label in this list that applies. Several will often fit at
once; the earliest one wins. Write it verbatim, nothing else in the field.

1. `Source mzml column empty` — the source table has no data rows.
2. `Aggregated .mgf/peak-list` — the source is a single aggregated `.mgf`.
3. `GNPS-generated UUID names` — source names are opaque GNPS UUIDs.
4. `Exact basename match` — every source basename is present in the metadata.
5. `Exact match (subset/superset)` — basenames match exactly where they match,
   but one side covers only part of the other.
6. `Separator + extension` — differs only by case, `.`/`_`/`-` separators, or
   file extension.
7. `One-token typo fix` — a single systematic typo in one token.
8. `Dropped replicate index` — a trailing `_NN` replicate/injection token must
   be dropped.
9. `Trailing batch suffix` — a trailing batch/scan/plate token must be dropped.
10. `Disjoint naming schemes` — no shared token; not reconcilable.

## If you cannot tell

Still write the block. Every field, filled with the numbers you actually
computed, `reconcilable: No` and `why: Disjoint naming schemes`, and explain
what was unclear in the body. Never omit the block and never stop before
writing the report.

## Report

Write the report to `$markdown`, in a single write, as your first and only
action. It **must start** with this block, verbatim keys, one line each, no
prose before it — the summary step parses it, so every field is mandatory:

```
task_id: $task_id
pmid: $pmid
reconcilable: <Yes|Partial|No>
n_metadata: <integer>
n_source: <integer>
n_matched: <integer>
source_ext: <extensions seen in the mzml column, comma separated, no spaces, e.g. .mzXML or .mzML,.mzXML; write (empty) if there are no data rows>
why: <exactly one label from the list above, verbatim>
```

Then short sections:
1. **Pattern analysis**: the naming tokens found on each side.
2. **Discrepancies**: what differs and why, with token analysis — distinguish
   meaningful tokens (sample id, condition, polarity) from arbitrary ones
   (scan numbers, well positions, file indices, batch numbers).
3. **Paper context**: does the paper explain the variation?
4. **Recommendation**: can these files be confidently matched, and how?

Write only the markdown report to `$markdown`.
NEVER READ env.json
""")


prompt_summary = Template("""
# Reconciliation summary + matcher

Every capsule under `$capsules` holds a `report.md` written by a per-capsule
reconciliation analyst. Read them all at once:

```
cat $capsules/*/report.md
```

## Task 1 — summary table

Write **one single markdown table** to `$summary` — no sections, no grouping
headings, no commentary before or after it. Just a `# Metadata reconciliation
summary` title and the table.

Each `report.md` starts with a `task_id: / pmid: / reconcilable: / n_metadata:
/ n_source: / n_matched: / source_ext: / why:` block. Copy every field straight
into the row without recomputing it; only `why` is rewritten, see below.

| Task ID | PMID | Reconcilable | # metadata files | # source files | # matched | Source ext | Why |
|---|---|---|---|---|---|---|---|

- One row per capsule (`<pmid>_<task_id>`). The same task id analysed under two
  papers gives two rows, one per PMID — do not merge them.
- **Why**: the analyst already wrote one of the ten labels below in its `why`
  field. Copy it verbatim like every other field — do not re-map it, do not
  reword it, do not invent a label. If a report's `why` is not one of the ten
  (an older report, free-text), map it onto the closest label and note that
  capsule at the end of your reply, not in the table.
- Sort the rows by PMID, then by task id.
- If a capsule has no `report.md`, skip it entirely.
- Every count is a plain integer, exactly as the block has it.

The ten labels, in the analyst's precedence order:

- `Source mzml column empty` — the source `mzml` column has no data rows.
- `Aggregated .mgf/peak-list` — the source is a single aggregated `.mgf`.
- `GNPS-generated UUID names` — source names are opaque GNPS UUIDs.
- `Exact basename match` — every source basename is present in the metadata.
- `Exact match (subset/superset)` — exact basenames, but one side covers only part of the other.
- `Separator + extension` — differs only by case, `.`/`_`/`-` separators or file extension.
- `One-token typo fix` — a single systematic typo in one token.
- `Dropped replicate index` — a trailing `_NN` replicate/injection token must be dropped.
- `Trailing batch suffix` — a trailing batch/scan/plate token must be dropped.
- `Disjoint naming schemes` — no shared token; not reconcilable.

## Task 2 — matcher

Copy `$base_matching` to a **new** script `$full_matching` and fill in its
`reconciliate(metadata, source)` function there. Do not modify `$base_matching`
— it is the untouched template; all your code goes to `$full_matching`.

- `reconciliate` receives the ReDU metadata rows of one task (`collectionID`,
  `filename`) and that task's source rows (**`mzml` is the only source column**),
  and must return a DataFrame of the two joined together: one row per source
  `mzml`, with the matched metadata `filename` and `collectionID`, left as NaN
  when nothing matches. A source file whose basename exists in several
  repositories yields one row per matching `collectionID`.
- The returned DataFrame must carry these columns, named exactly:
  `mzml`, `base`, `filename`, `collectionID`, `match_method`.
  - **`base`** — the distinct source basename the row was matched on. Downstream
    counting is done on `base`, so a file listed under several collections is
    still counted once.
  - **`match_method`** — `'exact'` for an exact basename match, `'other match'`
    when a looser strategy produced it, NaN when the row stayed unmatched.
- Implement one strategy per recurring reason in the summary table (strip the
  `f.ccms_peak/...` path prefix and compare basenames, case/extension
  normalisation, drop trailing replicate or scan tokens, ...), tried from the
  strictest to the loosest, and stop at the first that matches.
- Every `Yes`/`Partial` reason in the table must be covered by a strategy;
  cases the reports call `No` (disjoint naming schemes, aggregated `.mgf` peak
  lists) must stay unmatched — never force a match.
- Keep the rest of the script (constants, `read_*` helpers, `main`) working as
  is, so `python $full_matching` writes one CSV per task under `OUT_DIR`.

**Never read a CSV in full** — at most the first 20 rows (`head -n 20 <file>`),
and only to see the naming pattern. All filename matching and counting is done
with code (shell commands or a script) whose output you read, never by
comparing filename lists by hand.
""")


def capsule_path(value: str, cap: str) -> str:
    """A path from `env.json`, falling back to the capsule for files it holds."""
    path = Path(value)
    if path.exists():
        return value
    inside = CAPSULE_DIR / cap / path.name
    return inside.as_posix() if inside.exists() else value


def make_client(base_url: str, workers: int) -> AsyncOpencode:
    """A client sized for `workers` concurrent long-lived agent requests.

    Two defaults of the SDK are wrong for this workload:
      * max_retries=2 -> a timed-out agent run is silently replayed twice, so a
        failure costs 3x the tokens and 3x the timeout before it is reported.
      * max_connections=100 -> the pool must also hold the SSE event stream and
        the create/messages/delete calls, and pool waiting is charged to the
        request timeout.
    """
    return AsyncOpencode(
        base_url=base_url,
        max_retries=0,
        timeout=httpx.Timeout(CHAT_TIMEOUT, connect=5.0),
        http_client=DefaultAsyncHttpxClient(
            base_url=base_url,
            limits=httpx.Limits(
                max_connections=workers * 2 + 10,
                max_keepalive_connections=workers + 10,
            ),
        ),
    )


async def make_shards(log: logging.Logger) -> list[tuple[AsyncOpencode, asyncio.Semaphore]]:
    """One (client, slot semaphore) per opencode server, workers split evenly.

    Each server is checked up front: a shard that is not listening would
    otherwise only fail once capsules are already assigned to it.
    """
    per_server = max(1, -(-MAX_WORKERS // len(BASE_URLS)))
    shards = []
    for base_url in BASE_URLS:
        client = make_client(base_url, per_server)
        try:
            await client.app.get(timeout=5)
        except Exception as e:
            await client.close()
            for c, _ in shards:
                await c.close()
            raise SystemExit(
                f"opencode server not reachable at {base_url} ({e}).\n"
                f"Start one per port in RECON_PORTS, e.g.:\n"
                + "\n".join(f"  opencode serve --port {p} &" for p in PORTS)
            )
        shards.append((client, asyncio.Semaphore(per_server)))
    log.info("Using %d opencode server(s) at %s — %d workers each",
             len(shards), ", ".join(BASE_URLS), per_server)
    return shards


async def collect_usage(client: AsyncOpencode, session_id: str, log: logging.Logger):
    """Sum the token usage / cost of every assistant message of a session into USAGE."""
    try:
        messages = await client.session.messages(session_id)
    except Exception as e:
        log.warning("Could not read usage of session %s: %s", session_id, e)
        return
    for item in messages:
        info = item.info
        if info.role != "assistant":
            continue
        t = info.tokens
        USAGE["input"] += t.input
        USAGE["output"] += t.output
        USAGE["reasoning"] += t.reasoning
        USAGE["cache_read"] += t.cache.read
        USAGE["cache_write"] += t.cache.write
        USAGE["cost"] += info.cost


async def listen_for_events(client: AsyncOpencode, log: logging.Logger, stop_event: asyncio.Event):
    # timeout=None: the SSE stream must not die on the client default read timeout.
    stream = await client.event.list(timeout=None)
    try:
        async for event in stream:
            if stop_event.is_set():
                break
            if isinstance(event, EventMessagePartUpdated):
                part = event.properties.part
                if isinstance(part, TextPart):
                    text = (part.text or "").strip().replace("\n", " ")
                    if text:
                        log.info("[text] %s", text[:200])
                # elif isinstance(part, StepStartPart):
                #     log.info("[step-start]")
                elif isinstance(part, StepFinishPart):
                    log.info("[step-finish] cost=%.4f in=%d out=%d", part.cost, part.tokens.input, part.tokens.output)
                # elif isinstance(part, ToolPart):
                #     log.info("[tool] %s → %s", part.tool, part.state.status)
                elif isinstance(part, FilePart):
                    log.info("[file] %s (%s)", part.filename or part.url, part.mime)
                # elif isinstance(part, SnapshotPart):
                #     log.info("[snapshot]")
            elif isinstance(event, EventFileEdited):
                log.info("[file edited] %s", event.properties.file)
            elif isinstance(event, EventSessionError):
                log.error("[session error] %s", event.properties.error)
    except Exception as e:
        log.debug("Event stream ended: %s", e)


async def cleanup_session(client: AsyncOpencode, session_id: str, log: logging.Logger):
    """Collect usage and drop the session, without ever hanging the caller."""
    await collect_usage(client, session_id, log)
    try:
        await client.session.delete(session_id, timeout=60)
    except Exception as e:
        log.warning("Could not delete session %s: %s", session_id, e)


async def analyze_capsule(client: AsyncOpencode, cap: str, sem: asyncio.Semaphore):
    log = logging.getLogger(f"capsule.{cap}")
    report = CAPSULE_DIR / cap / "report.md"
    async with sem:
        if report.exists():
            log.info("[%s] Report already present, skipping", cap)
            return cap, True, None
        log.info("[%s] Starting analysis", cap)
        started = time.monotonic()
        with open(CAPSULE_DIR / cap / 'env.json', 'r') as f:
            env = json.load(f)
        # env.json was written with the package path of the day; anything it
        # points at inside the capsule is found from the capsule itself.
        env = {k: capsule_path(v, cap) for k, v in env.items()}
        # The report always goes to the capsule that is being analysed, whatever
        # env.json says — the agent writes to this path verbatim.
        env["markdown"] = (CAPSULE_DIR / cap / "report.md").as_posix()
        # The agent gets no reading step: both tables and the paper go into the
        # prompt in full, so the run is a single write of report.md.
        inlined = {
            key: Path(env[key]).read_text(encoding="utf-8", errors="replace")
            for key in ("source", "metadata", "paper")
        }
        # Capsule directories are named `<pmid>_<task_id>`. Passing both in
        # spares the analyst an inference, and a bad guess there silently drops
        # the row from the summary table.
        pmid, _, task_id = cap.partition("_")
        session = await client.session.create()
        try:
            response = await client.session.chat(
                id=session.id,
                model_id=MODEL_ID,
                provider_id=PROVIDER_ID,
                parts=[{"type": "text", "text": prompt_recon.substitute(
                    **{**env, **inlined}, task_id=task_id, pmid=pmid)}],
                extra_body={"model": {"providerID": PROVIDER_ID, "modelID": MODEL_ID}},
                timeout=CHAT_TIMEOUT,
            )
            for line in response.system or []:
                if line:
                    log.info("[%s] %s", cap, line)
            log.info("[%s] Analysis complete in %.1fs", cap, time.monotonic() - started)
            return cap, True, None
        except Exception as e:
            # The agent writes the report before the session loop ends, so a
            # client-side timeout does not mean the work was lost.
            if report.exists():
                log.warning("[%s] Call failed (%s) but report.md exists — keeping it", cap, e)
                return cap, True, None
            log.error("[%s] Failed: %s", cap, e)
            return cap, False, str(e)
        finally:
            CAPSULE_TIMES.append(time.monotonic() - started)
            await cleanup_session(client, session.id, log)


async def summarize_reports(client: AsyncOpencode):
    """One extra session that turns every capsule report into a summary + matcher."""
    global SUMMARY_TIME
    log = logging.getLogger("capsule.summary")
    started = time.monotonic()
    log.info("Summarizing reports from %d capsules", len(list(CAPSULE_DIR.glob("*/report.md"))))
    session = await client.session.create()
    try:
        prompt = prompt_summary.substitute(
            capsules=CAPSULE_DIR.as_posix().rstrip("/"),
            summary=SUMMARY_FILE.as_posix(),
            base_matching=BASE_MATCHING_FILE.as_posix(),
            full_matching=FULL_MATCHING_FILE.as_posix(),
        )
        response = await client.session.chat(
            id=session.id,
            model_id=MODEL_ID,
            provider_id=PROVIDER_ID,
            parts=[{"type": "text", "text": prompt}],
            extra_body={"model": {"providerID": PROVIDER_ID, "modelID": MODEL_ID}},
            timeout=SUMMARY_TIMEOUT,
        )
        for line in response.system or []:
            if line:
                log.info("%s", line)
        log.info("Summary written to %s", SUMMARY_FILE)
        return True
    except Exception as e:
        log.error("Summary failed: %s", e)
        return False
    finally:
        SUMMARY_TIME = time.monotonic() - started
        await cleanup_session(client, session.id, log)


async def run_opencode_loop():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    root_log = logging.getLogger("capsule")
    started = time.monotonic()

    shards = await make_shards(root_log)

    if MODE == "summary":
        capsules = []
    elif ONLY_CAPSULE:
        if not (CAPSULE_DIR / ONLY_CAPSULE).is_dir():
            raise SystemExit(f"No such capsule: {CAPSULE_DIR / ONLY_CAPSULE}")
        capsules = [ONLY_CAPSULE]
    else:
        capsules = sorted([
            d.name for d in CAPSULE_DIR.iterdir()
            if d.is_dir() and not (d / "report.md").exists()
        ])

    if not capsules and MODE != "summary":
        root_log.warning("No capsule left to analyze.")

    root_log.info("Found %d capsules — processing with %d workers", len(capsules), MAX_WORKERS)

    stop_event = asyncio.Event()
    # The /event stream is per server, so every shard needs its own listener.
    listener_tasks = [
        asyncio.create_task(listen_for_events(client, root_log, stop_event))
        for client, _ in shards
    ]

    # Round-robin: capsule cost is not known up front, and each shard has its
    # own slot semaphore, so a slow capsule only holds up its own server.
    tasks = []
    for i, cap in enumerate(capsules):
        client, sem = shards[i % len(shards)]
        tasks.append(analyze_capsule(client, cap, sem))
    results = await asyncio.gather(*tasks)

    succeeded = sum(1 for _, ok, _ in results if ok)
    failed = sum(1 for _, ok, _ in results if not ok)
    root_log.info("Analysis done: %d succeeded, %d failed", succeeded, failed)

    # A per-capsule container only writes its own report; the summary is a
    # separate run over the capsules that are done by then.
    if MODE == "capsules" or ONLY_CAPSULE:
        summarized = None
    else:
        summarized = await summarize_reports(shards[0][0])

    stop_event.set()
    # The listeners are parked on the SSE read; stop_event alone would only be
    # noticed on the next event, so cancel them instead of waiting forever.
    for task in listener_tasks:
        task.cancel()
    await asyncio.gather(*listener_tasks, return_exceptions=True)
    for client, _ in shards:
        await client.close()

    root_log.info("Done: %d succeeded, %d failed, summary %s", succeeded, failed,
                  "skipped" if summarized is None else "ok" if summarized else "failed")

    # Agent time is the sum of every agent run; with MAX_WORKERS in parallel it
    # is larger than the wall clock, which is the number that matters for cost.
    agent_time = sum(CAPSULE_TIMES) + SUMMARY_TIME
    avg_capsule = sum(CAPSULE_TIMES) / len(CAPSULE_TIMES) if CAPSULE_TIMES else 0.0
    root_log.info(
        "Total agent time: %.1fs (%d capsule agents %.1fs + summary %.1fs) - "
        "average capsule agent: %.1fs - wall clock: %.1fs",
        agent_time, len(CAPSULE_TIMES), sum(CAPSULE_TIMES), SUMMARY_TIME,
        avg_capsule, time.monotonic() - started,
    )

    total_tokens = USAGE["input"] + USAGE["output"] + USAGE["reasoning"]
    root_log.info(
        "Total tokens: %d (input=%d output=%d reasoning=%d cache_read=%d cache_write=%d) - total cost: $%.4f",
        total_tokens, USAGE["input"], USAGE["output"], USAGE["reasoning"],
        USAGE["cache_read"], USAGE["cache_write"], USAGE["cost"],
    )

    # One container per capsule: the exit status is how docker compose reports
    # which capsules failed, so a failed run must not exit 0.
    return failed == 0 and summarized is not False


if __name__ == "__main__":
    raise SystemExit(0 if asyncio.run(run_opencode_loop()) else 1)
