# Build context is the repo root (compose sets it), so shared/exercises.yaml is reachable.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    EXERCISES_YAML=/app/shared/exercises.yaml

WORKDIR /app
COPY server/pyproject.toml server/uv.lock ./
RUN uv sync --frozen --no-install-project

COPY server/ ./
COPY shared/exercises.yaml shared/exercise-photos.yaml shared/exercise-photos.sha256 ./shared/
RUN useradd --system --uid 10001 forgelab && mkdir /photos && chown -R forgelab /app /photos
USER forgelab

# Last, so a new commit doesn't rebuild the rest. From the Makefile, by way of compose.yaml.
ARG GIT_SHA="" GIT_BUILD=""
ENV GIT_SHA=$GIT_SHA GIT_BUILD=$GIT_BUILD

EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && python -m seed.load && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=*"]
