# API image. Build context is backend/ (the uv workspace root):
#   docker build -f apps/api/Dockerfile backend        (from the repo root)
#   make api-image                                      (ACR build, see infra/azure/README.md)
# The same image runs the API (default command) and the migration job
# (`alembic upgrade head`). No BuildKit-only syntax, so ACR Tasks can build it.

FROM ghcr.io/astral-sh/uv:0.13.7-python3.14-trixie-slim AS build

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app
COPY . .
# Only api and what it needs (core brings alembic); not the sandbox runner.
RUN uv sync --frozen --no-dev --no-editable --package api


FROM python:3.14-slim-trixie

RUN useradd --uid 1000 --create-home app
WORKDIR /app
COPY --from=build --chown=app:app /app/.venv /app/.venv
COPY --from=build --chown=app:app /app/alembic.ini /app/alembic.ini
COPY --from=build --chown=app:app /app/alembic /app/alembic

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    API_HOST=0.0.0.0 \
    API_PORT=8000

USER app
EXPOSE 8000
CMD ["api"]
