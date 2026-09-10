#!/bin/sh
# Start the opencode server, wait until it answers, then run the agent against
# it. Both live in this container, so the agent always talks to 127.0.0.1.
set -eu

PORT="${RECON_PORT:-54321}"
export RECON_PORTS="$PORT"

if [ -z "${DEEPSEEK_API_KEY:-}" ] && [ -z "${OPENAI_API_KEY:-}" ]; then
  echo "No provider key in the environment (DEEPSEEK_API_KEY / OPENAI_API_KEY)." >&2
  echo "run_docker.py passes them through; set one in .env or in your shell." >&2
  exit 1
fi

# opencode authenticates from its own auth store; write it from the environment
# so the host's ~/.local/share/opencode never has to be mounted.
mkdir -p /root/.local/share/opencode
python - <<'PY'
import json, os, pathlib

path = pathlib.Path("/root/.local/share/opencode/auth.json")
auth = json.loads(path.read_text()) if path.exists() else {}
for provider, var in (("deepseek", "DEEPSEEK_API_KEY"), ("openai", "OPENAI_API_KEY")):
    key = (os.environ.get(var) or "").strip()
    if key:
        auth[provider] = {"type": "api", "key": key}
path.write_text(json.dumps(auth))
path.chmod(0o600)
PY

# From here on the key lives only in opencode's auth store: dropping it from
# the environment keeps it out of the agent process and of anything the agent
# itself spawns.
unset DEEPSEEK_API_KEY OPENAI_API_KEY

opencode serve --port "$PORT" --hostname 127.0.0.1 \
  --log-level "${OPENCODE_LOG_LEVEL:-WARN}" --print-logs &
server=$!

ready=0
deadline="${RECON_SERVER_TIMEOUT:-120}"
i=0
while [ "$i" -lt "$deadline" ]; do
  if curl -sf "http://127.0.0.1:$PORT/app" >/dev/null 2>&1; then
    ready=1
    break
  fi
  # A server that died on start would otherwise only surface as a timeout.
  kill -0 "$server" 2>/dev/null || { echo "opencode serve exited during startup" >&2; exit 1; }
  sleep 1
  i=$((i + 1))
done
[ "$ready" = 1 ] || { echo "opencode server not ready after ${deadline}s" >&2; kill "$server" 2>/dev/null; exit 1; }
echo "opencode server ready on port $PORT"

set +e
# The compose file mounts this package under its own name and points here.
python "${RECON_AGENT:-/work/metadata_recon/agent.py}" "$@"
status=$?
set -e

kill "$server" 2>/dev/null || true
wait "$server" 2>/dev/null || true
exit "$status"
