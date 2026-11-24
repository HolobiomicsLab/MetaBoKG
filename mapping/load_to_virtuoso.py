"""Start the Virtuoso docker container, bulk-load the KG and link samples.

  1. docker compose -f docker-compose.virtuoso.yml up -d
  2. wait for http://localhost:8890/sparql to answer
  3. queue mapping/kg, Schema, Ontology via ld_dir(...)
  4. run --loaders rdf_loader_run() detached inside the container, poll
     DB.DBA.LOAD_LIST until every file is loaded, then checkpoint
  5. register the schema and ontology graphs as the 'owl' rule set
  6. run virtuoso/link_samples.sql (sample prov:wasDerivedFrom links)
  7. run virtuoso/spectrum_match_cosine.sql (cosine of each spectrum match,
     as RDF 1.2 triple-term reifiers; reads mapping/csv_output on /csv)

The load runs against the live server, not in /initdb.d, and LOAD_LIST
keeps each file's state. rdf_loader_run() turns the automatic checkpoints
off while it runs, so this script checkpoints every --checkpoint-every
seconds itself: an interrupted load (OOM, shutdown, docker restart) loses
at most the work since the last checkpoint. docker-compose.virtuoso.yml
also gives Virtuoso a long stop_grace_period, so that a docker stop or a
daemon restart lets it shut down cleanly, which checkpoints. Rerun the script to resume: ld_dir only
queues files LOAD_LIST does not hold yet, files left mid-load are
requeued, and the link and cosine inserts are idempotent. The loaders are detached
(docker exec -d), so they keep going if this script stops; rerunning it
then just waits for them.

Volume mapping (from docker-compose.virtuoso.yml):
  host mapping/kg       -> container /data       (graph: .../graph/main)
  host mapping/csv_output -> container /csv      (spectrum_matches.csv)
  host Schema           -> container /schema     (graph: .../graph/schema)
  host Ontology         -> container /ontology   (graph: .../graph/ontology)

The `Ontology/` directory is not tracked in git (the files are large and
have authoritative web copies). Use --populate-ontology to download the
expected set of external ontologies from their canonical URLs into the
local `Ontology/` folder before loading. Use --force-populate to refetch
files even if already present.

Use --reload to CLEAR the data graph and re-queue only /data (keeps schema /
ontology graphs in place). Use --no-start if Virtuoso is already running,
--status to print the load progress, --links-only to rerun the links
and the cosine annotations.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
import requests

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = REPO_ROOT / "docker-compose.virtuoso.yml"
ONTOLOGY_DIR = REPO_ROOT / "Ontology"
CONTAINER = "metabokg-virtuoso"
SPARQL_ENDPOINT = "http://localhost:8890/sparql"
ISQL_PORT = "1111"
ISQL_USER = "dba"
ISQL_PASSWORD = "dba"
LINK_SQL = REPO_ROOT / "virtuoso" / "link_samples.sql"
COSINE_SQL = REPO_ROOT / "virtuoso" / "spectrum_match_cosine.sql"

DATA_GRAPH = "https://ns.inria.fr/metaboKG/graph/main"
SCHEMA_GRAPH = "https://ns.inria.fr/metaboKG/graph/schema"
ONTOLOGY_GRAPH = "https://ns.inria.fr/metaboKG/graph/ontology"

# mapping.script writes gzipped N-Triples (per-job KGs and the spectrum
# match parts); *.ttl keeps older or hand-made Turtle files loadable.
DATA_PATTERNS = ("*.nt.gz", "*.ttl")
LOAD_DIRS: list[tuple[str, str, str]] = [
    *(("/data", pattern, DATA_GRAPH) for pattern in DATA_PATTERNS),
    ("/schema",   "*.ttl", SCHEMA_GRAPH),
    ("/ontology", "*.ttl", ONTOLOGY_GRAPH),
    ("/ontology", "*.owl", ONTOLOGY_GRAPH),
]

# Filename in Ontology/ -> canonical web URL.
# Mirrors the set of external ontologies used by MetaBoKG: SIO, MS,
# NCBITaxon, ENVO, Uberon, PROV-O, DCAT-3, CHMO, AFO. Files not listed
# here (project-internal artifacts) must be supplied by hand. NCIT is
# loaded only as the hand-made subset ncit_restricted.ttl: the full
# ncit.owl is not fetched, since *.owl would load it.
ONTOLOGY_URLS: dict[str, str] = {
    "sio.owl":          "https://semanticscience.org/ontology/sio.owl",
    "ms.owl":           "http://purl.obolibrary.org/obo/ms.owl",
    "envo.owl":         "http://purl.obolibrary.org/obo/envo.owl",
    "ncbitaxon.owl":    "http://purl.obolibrary.org/obo/ncbitaxon.owl",
    "uberon-base.owl":  "http://purl.obolibrary.org/obo/uberon/uberon-base.owl",
    "prov-o.ttl":       "https://www.w3.org/ns/prov.ttl",
    "dcat3.ttl":        "https://www.w3.org/ns/dcat3.ttl",
    "chmo.owl":         "http://purl.obolibrary.org/obo/chmo.owl",
    "afo.ttl":          "http://purl.allotrope.org/voc/afo/merged/REC/2026/03/merged-without-qudt-and-inferred",
}


def populate_ontology(force: bool) -> None:
    """Download external ontologies into ONTOLOGY_DIR.

    Files already present are skipped unless `force` is True. ncbitaxon.owl
    is large (hundreds of MB); downloads stream to
    disk to keep memory flat.
    """
    ONTOLOGY_DIR.mkdir(parents=True, exist_ok=True)
    for filename, url in ONTOLOGY_URLS.items():
        target = ONTOLOGY_DIR / filename
        if target.exists() and not force:
            print(f"[skip] {filename} already present ({target.stat().st_size:,} bytes)")
            continue
        tmp = target.with_suffix(target.suffix + ".part")
        print(f"[fetch] {url} -> {target}")
        try:
            with requests.get(url, stream=True, timeout=60, allow_redirects=True) as r:
                r.raise_for_status()
                with tmp.open("wb") as fh:
                    shutil.copyfileobj(r.raw, fh)
            tmp.replace(target)
            print(f"[ok]    {filename} ({target.stat().st_size:,} bytes)")
        except (requests.RequestException, OSError) as exc:
            if tmp.exists():
                tmp.unlink()
            print(f"[warn]  failed to fetch {filename}: {exc}", file=sys.stderr)


def start_compose() -> None:
    cmd = [
        "docker", "compose",
        "-f", str(COMPOSE_FILE),
        "up", "-d",
    ]
    print(f"[run] {' '.join(cmd)}")
    subprocess.run(cmd, check=True)


def wait_for_endpoint(timeout: float) -> None:
    print(f"[info] Waiting for {SPARQL_ENDPOINT} (timeout {timeout:.0f}s) ...")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = requests.get(
                SPARQL_ENDPOINT,
                params={"query": "ASK { ?s ?p ?o }"},
                timeout=5,
            )
            if r.status_code < 500:
                print(f"[info] Endpoint reachable (HTTP {r.status_code})")
                return
        except requests.RequestException:
            pass
        time.sleep(2)
    sys.exit(
        f"error: Virtuoso endpoint at {SPARQL_ENDPOINT} did not become "
        f"ready within {timeout:.0f}s"
    )


def _isql(script: str) -> str:
    """Run an isql script in the container and return its output.

    isql exits 0 on most SQL errors, so the output is checked for them.
    Very long lines (literals echoed back) are cut in what is printed.
    """
    proc = subprocess.run(
        ["docker", "exec", "-i", CONTAINER,
         "isql", ISQL_PORT, ISQL_USER, ISQL_PASSWORD],
        input=script.encode("utf-8"),
        capture_output=True,
    )
    out = proc.stdout.decode("utf-8", errors="replace")
    err = proc.stderr.decode("utf-8", errors="replace")
    if proc.returncode != 0 or "*** Error" in out + err:
        shown = "\n".join(line[:500] for line in (out + err).splitlines())
        sys.exit(f"isql failed (exit {proc.returncode}):\n{shown}")
    return out


def run_isql(script: str) -> None:
    print("[isql] ---- script ----")
    print(script.rstrip())
    print("[isql] ---- end script ----")
    out = _isql(script)
    for line in out.splitlines():
        print(line[:500])


def _query_ints(*selects: str) -> list[int]:
    """Integer scalar subqueries, read back through a marker string."""
    fmt = "@@" + "|".join(["%d"] * len(selects))
    out = _isql(f"SELECT sprintf('{fmt}', {', '.join(selects)});\n")
    m = re.search(r"@@([\d|]+)", out)
    if not m:
        sys.exit(f"could not parse isql output:\n{out[:2000]}")
    return [int(x) for x in m.group(1).split("|")]


def load_counts() -> tuple[int, int, int, int]:
    """(queued, loading, loaded, failed) files of DB.DBA.LOAD_LIST."""
    q, l, d, e = _query_ints(
        "(SELECT count(*) FROM DB.DBA.LOAD_LIST WHERE ll_state = 0)",
        "(SELECT count(*) FROM DB.DBA.LOAD_LIST WHERE ll_state = 1)",
        "(SELECT count(*) FROM DB.DBA.LOAD_LIST WHERE ll_state = 2)",
        "(SELECT count(*) FROM DB.DBA.LOAD_LIST WHERE ll_error IS NOT NULL)",
    )
    return q, l, d, e


def running_loaders() -> int:
    """rdf_loader_run() isql sessions running in the container."""
    proc = subprocess.run(
        ["docker", "exec", CONTAINER, "pgrep", "-fc", "rdf_loader_run"],
        capture_output=True, text=True,
    )
    return int(proc.stdout.strip() or 0)


def print_status() -> None:
    q, l, d, e = load_counts()
    print(
        f"[load] queued {q}, loading {l}, loaded {d}, with error {e}; "
        f"{running_loaders()} loader(s) running"
    )


def print_load_errors(limit: int = 20) -> None:
    out = _isql(
        f"SELECT TOP {limit} ll_file, substring(ll_error, 1, 300) "
        "FROM DB.DBA.LOAD_LIST WHERE ll_error IS NOT NULL;\n"
    )
    for line in out.splitlines():
        print(line[:500])


def queue_files(dirs: list[tuple[str, str, str]]) -> None:
    """Queue the files; ld_dir skips files LOAD_LIST already holds."""
    run_isql("".join(f"ld_dir('{p}', '{pat}', '{g}');\n" for p, pat, g in dirs))


def bulk_load(loaders: int, poll: float, checkpoint_every: float) -> None:
    """Load every queued file with detached loaders and wait for them.

    A file left in state 1 with no loader running was cut off by a crash
    or a restart: it is requeued. Errors stay in LOAD_LIST.ll_error. The
    loaders disable the automatic checkpoints, so one is run every
    ``checkpoint_every`` seconds while they work.
    """
    running = running_loaders()
    if not running:
        _isql("UPDATE DB.DBA.LOAD_LIST SET ll_state = 0 WHERE ll_state = 1;\n")
    q, _, _, _ = load_counts()
    for _ in range(max(0, loaders - running) if q else 0):
        subprocess.run(
            ["docker", "exec", "-d", CONTAINER, "isql", ISQL_PORT,
             ISQL_USER, ISQL_PASSWORD, "exec=rdf_loader_run();"],
            check=True,
        )
    start = last_checkpoint = time.monotonic()
    while True:
        q, l, d, e = load_counts()
        n = running_loaders()
        print(
            f"[load] {time.monotonic() - start:7.0f}s  queued {q}  loading {l}  "
            f"loaded {d}  errors {e}  loaders {n}",
            flush=True,
        )
        if q == 0 and l == 0 and n == 0:
            break
        if n == 0:
            sys.exit("error: no loader running but files are left; rerun to resume")
        if time.monotonic() - last_checkpoint >= checkpoint_every:
            print("[load] checkpoint", flush=True)
            _isql("checkpoint;\n")
            last_checkpoint = time.monotonic()
        time.sleep(poll)
    run_isql("checkpoint;\n")
    if e:
        print(f"[warn] {e} file(s) failed to load:", file=sys.stderr)
        print_load_errors()


def build_rule_set_script() -> str:
    return (
        f"rdfs_rule_set('owl', '{SCHEMA_GRAPH}');\n"
        f"rdfs_rule_set('owl', '{ONTOLOGY_GRAPH}');\n"
    )


def build_clear_data_script() -> str:
    # SPARQL CLEAR runs as one transaction and outgrows
    # TransactionAfterImageLimit on the full graph: delete row by row
    # with transaction logging off instead, then checkpoint.
    return (
        "log_enable(2, 1);\n"
        f"DELETE FROM DB.DBA.RDF_QUAD WHERE G = iri_to_id('{DATA_GRAPH}');\n"
        "log_enable(1);\n"
        f"DELETE FROM DB.DBA.LOAD_LIST WHERE ll_graph = '{DATA_GRAPH}';\n"
        "checkpoint;\n"
    )


def link_samples() -> None:
    print(f"[links] {LINK_SQL.relative_to(REPO_ROOT)}")
    run_isql(LINK_SQL.read_text())


def spectrum_match_cosine() -> None:
    """Annotate each spectrum match with its cosine (streams the 17 GB CSV,
    takes hours)."""
    print(f"[cosine] {COSINE_SQL.relative_to(REPO_ROOT)}")
    run_isql(COSINE_SQL.read_text())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--no-start",
        action="store_true",
        help="Skip 'docker compose up -d' (Virtuoso already running).",
    )
    parser.add_argument(
        "--reload",
        action="store_true",
        help=(
            f"CLEAR <{DATA_GRAPH}> and reload only /data; keep schema and "
            "ontology graphs intact."
        ),
    )
    parser.add_argument(
        "--wait-timeout",
        type=float,
        default=180.0,
        help="Seconds to wait for the SPARQL endpoint (default: 180).",
    )
    parser.add_argument(
        "--populate-ontology",
        action="store_true",
        help=(
            "Download missing external ontologies from their canonical URLs "
            f"into {ONTOLOGY_DIR.relative_to(REPO_ROOT)}/ before loading."
        ),
    )
    parser.add_argument(
        "--force-populate",
        action="store_true",
        help=(
            "Re-download every ontology listed in ONTOLOGY_URLS, overwriting "
            "any local copy. Implies --populate-ontology."
        ),
    )
    parser.add_argument(
        "--populate-only",
        action="store_true",
        help="Only populate Ontology/ and exit; skip Virtuoso start and load.",
    )
    parser.add_argument(
        "--loaders",
        type=int,
        default=4,
        help="Parallel rdf_loader_run() sessions (default: 4).",
    )
    parser.add_argument(
        "--poll",
        type=float,
        default=60.0,
        help="Seconds between load progress lines (default: 60).",
    )
    parser.add_argument(
        "--checkpoint-every",
        type=float,
        default=1800.0,
        help="Seconds between checkpoints during the load (default: 1800).",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Print the load progress and the files that failed, then exit.",
    )
    parser.add_argument(
        "--links-only",
        action="store_true",
        help=f"Only run {LINK_SQL.relative_to(REPO_ROOT)} and "
             f"{COSINE_SQL.relative_to(REPO_ROOT)} on the loaded graph.",
    )
    args = parser.parse_args()

    if args.populate_ontology or args.force_populate or args.populate_only:
        populate_ontology(force=args.force_populate)
        if args.populate_only:
            print("[done] Ontology directory populated.")
            return 0

    if not COMPOSE_FILE.exists():
        sys.exit(f"compose file not found: {COMPOSE_FILE}")

    if args.status:
        print_status()
        print_load_errors()
        return 0

    if not args.no_start:
        start_compose()

    wait_for_endpoint(timeout=args.wait_timeout)

    if not args.links_only:
        if args.reload:
            run_isql(build_clear_data_script())
            queue_files([d for d in LOAD_DIRS if d[2] == DATA_GRAPH])
        else:
            queue_files(LOAD_DIRS)
        bulk_load(args.loaders, args.poll, args.checkpoint_every)
        run_isql(build_rule_set_script())
    link_samples()
    spectrum_match_cosine()
    run_isql("checkpoint;\n")

    print("[done] Virtuoso load complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
