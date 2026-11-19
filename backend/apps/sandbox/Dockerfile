# Sandbox image: the turn runner plus everything the agent's own scripts need.
# Build context is backend/ (the uv workspace root):
#   make sandbox-image                      # native platform, for local runs
#   make sandbox-image platform=linux/amd64 # for ACA Sandboxes
# Egress is denied at runtime, so there is no pip or apt in the sandbox: whatever
# the agent may need has to be installed here.
FROM python:3.14-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /bin/uv

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates curl fonts-dejavu-core git poppler-utils procps \
    && rm -rf /var/lib/apt/lists/*

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /src
# Third-party dependencies first, so source changes don't reinstall them. The
# workspace needs every member's pyproject.toml to resolve, even unused ones.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=apps/api/pyproject.toml,target=apps/api/pyproject.toml \
    --mount=type=bind,source=apps/sandbox/pyproject.toml,target=apps/sandbox/pyproject.toml \
    --mount=type=bind,source=packages/agent-protocol/pyproject.toml,target=packages/agent-protocol/pyproject.toml \
    --mount=type=bind,source=packages/core/pyproject.toml,target=packages/core/pyproject.toml \
    uv sync --frozen --no-dev --package sandbox --no-install-workspace

COPY packages/agent-protocol packages/agent-protocol
COPY apps/sandbox apps/sandbox
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=apps/api/pyproject.toml,target=apps/api/pyproject.toml \
    --mount=type=bind,source=packages/core/pyproject.toml,target=packages/core/pyproject.toml \
    uv sync --frozen --no-dev --package sandbox --no-editable
# Installed non-editable into /opt/venv, so the sources aren't needed.
RUN rm -rf /src

# Claude Code refuses bypassPermissions as root, so the runner runs as uid 1000.
RUN useradd --uid 1000 --create-home --shell /bin/bash agent \
    && mkdir -p /workspace /home/agent/turns \
    && chown agent:agent /workspace /home/agent/turns
# Root-owned: the launcher runs it as root to cap the agent's commands.
COPY --chmod=755 apps/sandbox/bin/agent-cgroup /usr/local/sbin/agent-cgroup

ENV PATH=/opt/venv/bin:$PATH \
    HOME=/home/agent \
    # The egress proxy replaces this header with the real key.
    ANTHROPIC_API_KEY=placeholder \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
    DISABLE_AUTOUPDATER=1 \
    CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 \
    ENABLE_CLAUDEAI_MCP_SERVERS=false \
    # The sweeper assumes no command runs longer than 10 minutes.
    BASH_DEFAULT_TIMEOUT_MS=120000 \
    BASH_MAX_TIMEOUT_MS=600000 \
    # Trust the system store, where the TLS-inspecting egress proxy's CA lives.
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    NODE_EXTRA_CA_CERTS=/etc/ssl/certs/ca-certificates.crt

# Root, so the launcher's exec can set up cgroups; it starts the runner as agent.
USER root
WORKDIR /workspace
# The launcher execs `runner /home/agent/turns/<turn_id>.json`; this only keeps a
# local container alive.
CMD ["sleep", "infinity"]
