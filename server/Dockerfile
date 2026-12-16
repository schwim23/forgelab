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
COPY shared/exercises.yaml ./shared/exercises.yaml
RUN useradd --system --uid 10001 forgelab && chown -R forgelab /app
USER forgelab

EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && python -m seed.load && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=*"]
