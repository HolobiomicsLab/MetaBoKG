"""Start the Virtuoso docker container and bulk-load TTL / OWL files.

Mirrors the load flow documented in README.md:

  1. docker compose -f docker-compose.virtuoso.yml up -d
  2. wait for http://localhost:8890/sparql to answer
  3. queue mapping/kg, Schema, Ontology via ld_dir(...)
  4. rdf_loader_run() + checkpoint

Volume mapping (from docker-compose.virtuoso.yml):
  host mapping/kg       -> container /data       (graph: .../graph/main)
  host Schema           -> container /schema     (graph: .../graph/schema)
  host Ontology         -> container /ontology   (graph: .../graph/ontology)

The `Ontology/` directory is not tracked in git (the files are large and
have authoritative web copies). Use --populate-ontology to download the
expected set of external ontologies from their canonical URLs into the
local `Ontology/` folder before loading. Use --force-populate to refetch
files even if already present.

Use --reload to CLEAR the data graph and re-queue only /data (keeps schema /
ontology graphs in place). Use --no-start if Virtuoso is already running.
"""

from __future__ import annotations

import argparse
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

DATA_GRAPH = "https://ns.inria.fr/metaboKG/graph/main"
SCHEMA_GRAPH = "https://ns.inria.fr/metaboKG/graph/schema"
ONTOLOGY_GRAPH = "https://ns.inria.fr/metaboKG/graph/ontology"

LOAD_DIRS: list[tuple[str, str, str]] = [
    ("/data",     "*.ttl", DATA_GRAPH),
    ("/schema",   "*.ttl", SCHEMA_GRAPH),
    ("/ontology", "*.ttl", ONTOLOGY_GRAPH),
    ("/ontology", "*.owl", ONTOLOGY_GRAPH),
]

# Filename in Ontology/ -> canonical web URL.
# Mirrors the set of external ontologies used by MetaBoKG: SIO, MS,
# NCBITaxon, ENVO, NCIT, Uberon, PROV-O, DCAT-3, CHMO, AFO. Files not
# listed here (project-internal artifacts) must be supplied by hand.
ONTOLOGY_URLS: dict[str, str] = {
    "sio.owl":          "https://semanticscience.org/ontology/sio.owl",
    "ms.owl":           "http://purl.obolibrary.org/obo/ms.owl",
    "envo.owl":         "http://purl.obolibrary.org/obo/envo.owl",
    "ncbitaxon.owl":    "http://purl.obolibrary.org/obo/ncbitaxon.owl",
    "ncit.owl":         "http://purl.obolibrary.org/obo/ncit.owl",
    "uberon-base.owl":  "http://purl.obolibrary.org/obo/uberon/uberon-base.owl",
    "prov-o.ttl":       "https://www.w3.org/ns/prov.ttl",
    "dcat3.ttl":        "https://www.w3.org/ns/dcat3.ttl",
    "chmo.owl":         "http://purl.obolibrary.org/obo/chmo.owl",
    "afo.ttl":          "http://purl.allotrope.org/voc/afo/merged/REC/2026/03/merged-without-qudt-and-inferred",
}


def populate_ontology(force: bool) -> None:
    """Download external ontologies into ONTOLOGY_DIR.

    Files already present are skipped unless `force` is True. ncbitaxon.owl
    and ncit.owl are large (hundreds of MB to ~2 GB); downloads stream to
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


def run_isql(script: str) -> None:
    print("[isql] ---- script ----")
    print(script.rstrip())
    print("[isql] ---- end script ----")
    proc = subprocess.run(
        ["docker", "exec", "-i", CONTAINER,
         "isql", ISQL_PORT, ISQL_USER, ISQL_PASSWORD],
        input=script.encode("utf-8"),
        capture_output=True,
    )
    out = proc.stdout.decode("utf-8", errors="replace")
    err = proc.stderr.decode("utf-8", errors="replace")
    if out:
        sys.stdout.write(out)
    if err:
        sys.stderr.write(err)
    if proc.returncode != 0:
        sys.exit(f"isql exited with code {proc.returncode}")


def build_full_load_script() -> str:
    lines: list[str] = []
    for path, pattern, graph in LOAD_DIRS:
        lines.append(f"ld_dir('{path}', '{pattern}', '{graph}');")
    lines.append("rdf_loader_run();")
    lines.append("checkpoint;")
    lines.append("SELECT ll_state, count(*) FROM DB.DBA.LOAD_LIST GROUP BY ll_state;")
    return "\n".join(lines) + "\n"


def build_reload_data_script() -> str:
    return (
        f"SPARQL CLEAR GRAPH <{DATA_GRAPH}>;\n"
        f"DELETE FROM DB.DBA.LOAD_LIST WHERE ll_graph = '{DATA_GRAPH}';\n"
        f"ld_dir('/data', '*.ttl', '{DATA_GRAPH}');\n"
        "rdf_loader_run();\n"
        "checkpoint;\n"
        "SELECT ll_state, count(*) FROM DB.DBA.LOAD_LIST GROUP BY ll_state;\n"
    )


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
    args = parser.parse_args()

    if args.populate_ontology or args.force_populate or args.populate_only:
        populate_ontology(force=args.force_populate)
        if args.populate_only:
            print("[done] Ontology directory populated.")
            return 0

    if not COMPOSE_FILE.exists():
        sys.exit(f"compose file not found: {COMPOSE_FILE}")

    if not args.no_start:
        start_compose()

    wait_for_endpoint(timeout=args.wait_timeout)

    script = build_reload_data_script() if args.reload else build_full_load_script()
    run_isql(script)

    print("[done] Virtuoso load complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
