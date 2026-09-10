"""Run the metadata reconciliation with one docker container per capsule.

Each container carries its own `opencode serve` *and* the agent driving it, and
sees only its own capsule (bind-mounted read-write) plus the paper that capsule
points at (read-only): one agent, one capsule, so nothing here needs workers.
Nothing else of the project is exposed, and no host opencode config or auth
store is mounted — the image ships the base config, and the provider key is
passed through the environment.

    uv run <this package>/run_docker.py                 # every pending capsule, 20 at a time
    uv run <this package>/run_docker.py --max-parallel 0  # all of them at once

Containers are started one-off with `compose run --rm`, so each one is removed
as soon as its capsule is done and nothing piles up in `docker ps -a`. Their
output goes to `<this package>/logs/<capsule>.log`.
    uv run <this package>/run_docker.py --capsule 27798598_b28463fdb3ce4d6cbc4bc6ea0129fdf3

Once every report is in, the summary pass runs on the host against a host
opencode server — it reads the reports straight out of the capsules:

    opencode serve --port 54321 &
    RECON_MODE=summary uv run <this package>/agent.py

The generated `docker-compose.recon.yml` holds every capsule as a service, so
`docker compose -f docker-compose.recon.yml up recon-<capsule>` also works on
its own.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# The package name is mirrored inside the container (/work/<PKG>/...), so
# renaming this directory moves the mounts with it and agent.py follows.
PKG = Path(__file__).resolve().parent.name
CAPSULE_DIR = ROOT / PKG / "capsules"
COMPOSE_FILE = ROOT / "docker-compose.recon.yml"
DOCKER_CTX = f"./{PKG}/docker"
PROJECT = "metabokg-recon"
IMAGE = "metabokg-recon:latest"
BUILD_SERVICE = "recon-image"
# The provider key is looked up in the environment, then .env, then the host
# opencode auth store, and handed to `docker compose` as environment only — it
# is never written into the generated compose file, and .env is not mounted:
# a container sees its capsule, its paper and agent.py, nothing else.
KEY_VARS = ("DEEPSEEK_API_KEY", "OPENAI_API_KEY")
AUTH_FILE = Path.home() / ".local" / "share" / "opencode" / "auth.json"
PROVIDER_OF = {"DEEPSEEK_API_KEY": "deepseek", "OPENAI_API_KEY": "openai"}


def key_var(provider: str) -> str:
    """The env var holding `provider`'s key — the only one a container is given."""
    for var, name in PROVIDER_OF.items():
        if name == provider:
            return var
    raise SystemExit(f"No known key variable for provider {provider!r} "
                     f"(known: {', '.join(sorted(PROVIDER_OF.values()))})")


def y(value: str) -> str:
    """A YAML-safe scalar. JSON strings are valid YAML, quoting included."""
    return json.dumps(value)


def load_keys() -> dict[str, str]:
    """Provider keys, from the environment, then `.env`, then opencode's auth.json."""
    keys = {var: os.environ[var].strip() for var in KEY_VARS if os.environ.get(var, "").strip()}

    dotenv = ROOT / ".env"
    if dotenv.exists():
        for line in dotenv.read_text().splitlines():
            name, _, value = line.partition("=")
            name, value = name.strip(), value.strip().strip("'\"")
            if name in KEY_VARS and value and name not in keys:
                keys[name] = value

    if AUTH_FILE.exists():
        try:
            auth = json.loads(AUTH_FILE.read_text())
        except json.JSONDecodeError:
            auth = {}
        for var, provider in PROVIDER_OF.items():
            entry = auth.get(provider) or {}
            if var not in keys and entry.get("type") == "api" and entry.get("key"):
                keys[var] = entry["key"].strip()
    return keys


def capsule_service(cap: str, args) -> str:
    """The compose service running capsule `cap`, mounting only what it reads."""
    env = json.loads((CAPSULE_DIR / cap / "env.json").read_text())
    # /work mirrors the project root, so every mount sits at its own project
    # relative path and the paths agent.py builds hold on both sides.
    paper = Path(env["paper"]).as_posix()
    mounts = [
        f"./{PKG}/agent.py:/work/{PKG}/agent.py:ro",
        f"./{PKG}/capsules/{cap}:/work/{PKG}/capsules/{cap}",
        f"./{paper}:/work/{paper}:ro",
    ]
    lines = [
        f"  recon-{cap}:",
        f"    image: {IMAGE}",
        f"    init: true",
        f'    restart: "no"',
        f"    stop_grace_period: 30s",
        f"    working_dir: /work",
        f"    environment:",
        f"      - {key_var(args.provider)}",
        f"      - RECON_AGENT=/work/{PKG}/agent.py",
        f"      - RECON_CAPSULE={cap}",
        f"      - RECON_MODE=capsules",
        f"      - RECON_MODEL=${{RECON_MODEL:-{args.model}}}",
        f"      - RECON_PROVIDER=${{RECON_PROVIDER:-{args.provider}}}",
        f"      - RECON_CHAT_TIMEOUT=${{RECON_CHAT_TIMEOUT:-{args.chat_timeout}}}",
        f"    volumes:",
    ]
    lines += [f"      - {y(m)}" for m in mounts]
    return "\n".join(lines)


def build_service() -> str:
    """A service that exists only to carry the image build.

    The capsule services all run the same tag, so the image is built once from
    here and they simply use it; the `build` profile keeps this one out of `up`.
    """
    return "\n".join([
        f"  {BUILD_SERVICE}:",
        f"    image: {IMAGE}",
        f"    build:",
        f"      context: {DOCKER_CTX}",
        f'    profiles: ["build"]',
        f'    command: ["--version"]',
    ])


def all_capsules() -> list[str]:
    return sorted(d.name for d in CAPSULE_DIR.iterdir()
                  if d.is_dir() and (d / "env.json").exists())


def write_compose(capsules: list[str], args) -> None:
    body = "\n".join([
        f"# Generated by {PKG}/run_docker.py — do not edit by hand.",
        f"# One service per capsule ({len(capsules)}). The summary pass runs on the host:",
        f"#   RECON_MODE=summary uv run {PKG}/agent.py",
        # Its own project, so it never treats docker-compose.virtuoso.yml's
        # container as an orphan of this one.
        f"name: {PROJECT}",
        "services:",
        build_service(),
        *[capsule_service(cap, args) for cap in capsules],
        "",
    ])
    COMPOSE_FILE.write_text(body)


def container_name(cap: str) -> str:
    return f"metabokg-recon-{cap}"


def drop_stale(caps: list[str], env: dict) -> None:
    """Remove containers left over from an earlier run of the same capsules.

    `compose run --name` fails on a name that still exists, and an interrupted
    run leaves its containers behind.
    """
    names = [container_name(c) for c in caps]
    existing = subprocess.run(
        ["docker", "ps", "-aq", "--filter", "name=^metabokg-recon-"],
        cwd=ROOT, env=env, capture_output=True, text=True,
    )
    if not existing.stdout.strip():
        return
    listed = subprocess.run(
        ["docker", "inspect", "--format", "{{.Name}}", *existing.stdout.split()],
        cwd=ROOT, env=env, capture_output=True, text=True,
    )
    stale = [n.lstrip("/") for n in listed.stdout.split() if n.lstrip("/") in names]
    if stale:
        print(f"Removing {len(stale)} leftover container(s)")
        subprocess.run(["docker", "rm", "-f", *stale], cwd=ROOT, env=env,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_capsule(cap: str, env: dict, log_dir: Path) -> tuple[str, int, float]:
    """One capsule, in its own container, removed the moment the task ends.

    `compose run --rm` is what makes that removal automatic: no exited
    container is left behind, whether the agent succeeded, failed or was
    interrupted. Its output goes to a per-capsule log file — 147 interleaved
    agent streams on one terminal are unreadable.
    """
    argv = [
        "docker", "compose", "-f", str(COMPOSE_FILE), "run",
        "--rm", "--no-TTY", "--name", container_name(cap), f"recon-{cap}",
    ]
    started = time.monotonic()
    with open(log_dir / f"{cap}.log", "w") as log:
        code = subprocess.call(argv, cwd=ROOT, env=env, stdout=log,
                               stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    return cap, code, time.monotonic() - started


def compose(*cmd: str, env: dict, check: bool = True) -> int:
    argv = ["docker", "compose", "-f", str(COMPOSE_FILE), *cmd]
    print("$", " ".join(argv), flush=True)
    code = subprocess.call(argv, cwd=ROOT, env=env)
    if check and code != 0:
        raise SystemExit(code)
    return code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--capsule", action="append", default=[],
                        help="run only this capsule (repeatable); default: every capsule "
                             "without a report.md")
    parser.add_argument("--force", action="store_true",
                        help="also run capsules that already have a report.md "
                             "(the agent itself skips an existing report, so delete it first)")
    parser.add_argument("--max-parallel", type=int, default=20,
                        help="containers at a time (default 20); 0 starts them all at once, "
                             "which is one opencode server per capsule and heavy on RAM")
    parser.add_argument("--no-build", action="store_true", help="skip the image build")
    parser.add_argument("--gen-only", action="store_true",
                        help="only regenerate docker-compose.recon.yml")
    parser.add_argument("--model", default=os.environ.get("RECON_MODEL", "deepseek-v4-flash"))
    parser.add_argument("--provider", default=os.environ.get("RECON_PROVIDER", "deepseek"))
    parser.add_argument("--chat-timeout", default=os.environ.get("RECON_CHAT_TIMEOUT", "900"))
    args = parser.parse_args()

    if shutil.which("docker") is None:
        raise SystemExit("docker not found in PATH")
    if not CAPSULE_DIR.is_dir():
        raise SystemExit(f"No capsule directory at {CAPSULE_DIR}")

    known = all_capsules()
    write_compose(known, args)
    print(f"Wrote {COMPOSE_FILE.relative_to(ROOT)} — {len(known)} capsule services")
    if args.gen_only:
        return 0

    var = key_var(args.provider)
    keys = load_keys()
    if var not in keys:
        raise SystemExit(
            f"No key for provider {args.provider!r}. Set {var} in your shell or in .env, "
            f"or log in on the host with `opencode auth login` ({AUTH_FILE})."
        )
    print(f"Passing through: {var}")
    # The key reaches the containers as environment only — never through the
    # generated compose file, and .env itself is not mounted anywhere.
    env = {**os.environ, var: keys[var]}

    if args.capsule:
        unknown = [c for c in args.capsule if c not in known]
        if unknown:
            raise SystemExit(f"Unknown capsule(s): {', '.join(unknown)}")
        selected = args.capsule
    elif args.force:
        selected = known
    else:
        selected = [c for c in known if not (CAPSULE_DIR / c / "report.md").exists()]

    if not args.no_build:
        compose("--profile", "build", "build", BUILD_SERVICE, env=env)

    failed: list[str] = []
    if selected:
        log_dir = ROOT / PKG / "logs"
        log_dir.mkdir(exist_ok=True)
        drop_stale(selected, env)
        parallel = args.max_parallel if args.max_parallel > 0 else len(selected)
        print(f"Running {len(selected)} capsule(s), {parallel} container(s) at a time — "
              f"logs in {log_dir.relative_to(ROOT)}/")
        # A pool, not batches: a finished capsule frees its slot immediately,
        # so a slow one never holds back the ones behind it.
        with ThreadPoolExecutor(max_workers=parallel) as pool:
            pending = {pool.submit(run_capsule, cap, env, log_dir): cap for cap in selected}
            try:
                for n, future in enumerate(as_completed(pending), start=1):
                    cap, code, elapsed = future.result()
                    if code != 0:
                        failed.append(cap)
                    print(f"[{n:3d}/{len(selected)}] {'ok  ' if code == 0 else 'FAIL'} "
                          f"{cap} ({elapsed:.0f}s)", flush=True)
            except KeyboardInterrupt:
                # `compose run --rm` tears its own container down on the signal;
                # what is left is to stop handing out new ones.
                print("Interrupted — cancelling the capsules that had not started")
                for future in pending:
                    future.cancel()
                raise
    else:
        print("No capsule to run.")

    done = sum(1 for c in known if (CAPSULE_DIR / c / "report.md").exists())
    print(f"Reports present: {done}/{len(known)}")
    if failed:
        print(f"{len(failed)} capsule(s) failed: {', '.join(failed[:5])}"
              f"{' ...' if len(failed) > 5 else ''}")
        print(f"Their logs are in {(ROOT / PKG / 'logs').relative_to(ROOT)}/<capsule>.log")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
