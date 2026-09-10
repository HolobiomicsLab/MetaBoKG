# One image, one container per capsule: it carries both the opencode server and
# the agent that drives it, so a capsule never shares a server with another one.
FROM python:3.12-slim

ARG OPENCODE_VERSION=1.18.27

ENV DEBIAN_FRONTEND=noninteractive \
    OPENCODE_DISABLE_AUTOUPDATE=1 \
    PATH="/root/.opencode/bin:${PATH}" \
    PYTHONUNBUFFERED=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl unzip git \
 && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL https://opencode.ai/install | VERSION=${OPENCODE_VERSION} bash \
 && opencode --version

# Only what agent.py imports — the project's own dependencies (morph-kgc,
# docling, ...) play no part in a reconciliation run.
RUN pip install --no-cache-dir "opencode-ai>=0.1.0a36" "httpx>=0.27"

# The base opencode config lives in the image: no host ~/.config/opencode is
# mounted, so a container is reproducible and carries no local MCP servers.
COPY opencode.json /root/.config/opencode/opencode.json
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

# /work mirrors the project root: capsule env.json holds project-relative paths
# (metadata_recon/capsules/<cap>/source.csv, data_retriever/papers_md/...), and
# the bind mounts reproduce them under this working directory.
WORKDIR /work

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
