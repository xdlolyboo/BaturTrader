# deploy/Dockerfile — Shared Python 3.12 + uv workspace image for all BaturTrade services
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# 1. Install workspace dependencies first for optimal layer caching
COPY pyproject.toml uv.lock ./
COPY packages/common/pyproject.toml ./packages/common/pyproject.toml
COPY services/ingest/pyproject.toml ./services/ingest/pyproject.toml
COPY services/engine/pyproject.toml ./services/engine/pyproject.toml
COPY services/executor/pyproject.toml ./services/executor/pyproject.toml
COPY services/sentiment/pyproject.toml ./services/sentiment/pyproject.toml
COPY services/telegram/pyproject.toml ./services/telegram/pyproject.toml
COPY services/cloud/pyproject.toml ./services/cloud/pyproject.toml

RUN uv sync --frozen --all-packages --no-install-workspace --no-dev

# 2. Copy source code and install workspace packages
COPY packages ./packages
COPY services ./services
COPY migrations ./migrations
COPY scripts ./scripts
COPY alembic.ini ./alembic.ini

RUN uv sync --frozen --all-packages --no-dev

# Runtime: use the pre-built venv directly; never let `uv run` re-sync or write a cache
# as the non-root user (the venv is root-owned and /home/batur would not exist).
ENV PATH="/app/.venv/bin:${PATH}" \
    UV_NO_SYNC=1 \
    UV_CACHE_DIR=/tmp/uv-cache

# Create non-root runtime user (with a home directory)
RUN groupadd --gid 10001 batur && useradd --uid 10001 --gid batur --create-home --shell /bin/false batur
USER batur

# Default command overridden per service in docker-compose.yml
CMD ["uv", "run", "conncheck", "--help"]
