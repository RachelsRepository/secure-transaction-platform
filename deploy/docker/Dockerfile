# syntax=docker/dockerfile:1.7

FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH="/app/src"

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.12.0 /uv /usr/local/bin/uv

FROM base AS builder

COPY pyproject.toml README.md LICENSE uv.lock ./
COPY src ./src

RUN uv sync --frozen --no-dev

FROM base AS runtime

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin stip

COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/src /app/src
COPY --from=builder /app/pyproject.toml /app/README.md /app/LICENSE /app/
COPY alembic.ini /app/alembic.ini
COPY alembic /app/alembic

USER stip

EXPOSE 8000

CMD ["uvicorn", "stip.main:app", "--host", "0.0.0.0", "--port", "8000"]
