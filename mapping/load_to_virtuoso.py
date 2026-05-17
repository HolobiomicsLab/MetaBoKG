"""Start the Virtuoso docker container and bulk-load TTL / OWL files.

Mirrors the load flow documented in README.md:

  1. docker compose -f docker-compose.virtuoso.yml up -d
  2. wait for http://localhost:8890/sparql to answer
  3. queue mapping/kg, Graph/Schema, Ontology via ld_dir(...)
  4. rdf_loader_run() + checkpoint

Volume mapping (from docker-compose.virtuoso.yml):
  host mapping/kg       -> container /data       (graph: .../graph/main)
  host Graph/Schema     -> container /schema     (graph: .../graph/schema)
  host Ontology         -> container /ontology   (graph: .../graph/ontology)

Use --reload to CLEAR the data graph and re-queue only /data (keeps schema /
ontology graphs in place). Use --no-start if Virtuoso is already running.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

import requests

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = REPO_ROOT / "docker-compose.virtuoso.yml"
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
    args = parser.parse_args()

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
