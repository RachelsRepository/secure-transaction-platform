# Secure Transaction Integration Platform (STIP)

Production-style backend portfolio project demonstrating secure APIs, wallet ledger
processing, fictional provider integrations, event-driven architecture, reconciliation,
observability, and cloud-native deployment.

Built with **Python 3.13**, **FastAPI**, **SQLAlchemy**, **PostgreSQL**, **Redis**,
**Kafka/Redpanda**, **Docker Compose**, **GitHub Actions**, **Terraform**, and **Kubernetes**.

> Entirely original. Fictional providers and synthetic domain models only.
> No proprietary code, APIs, schemas, or business logic from any employer.

## Architecture

Clean Architecture with dependency inversion:

```text
Presentation (FastAPI)
        ↓
Application (use cases + ports)
        ↓
Domain (entities, value objects, rules)
        ↓
Infrastructure (Postgres, Redis, Kafka, providers)
```

Domain and application layers stay free of framework imports. Adapters and the
composition root live under `src/stip/infrastructure` and `src/stip/main.py`.

## Repository layout

```text
src/stip/
  domain/            # Business rules
  application/       # Use cases and ports
  infrastructure/    # Adapters (DB, config, logging, …)
  presentation/      # HTTP API
  workers/           # Background processors
alembic/             # Schema migrations
deploy/docker/       # Container image
docs/                # Architecture and ops documentation
tests/
  unit/
  integration/
  e2e/
```

## Prerequisites

- Python 3.13+
- [uv](https://docs.astral.sh/uv/) 0.12+
- Docker and Docker Compose (for PostgreSQL/Redis and full stack)

## Quick start

```bash
# Clone and enter the repository
cd secure-transaction-platform

# Create a local env file
cp .env.example .env

# Install Python dependencies (creates .venv and uv.lock)
uv sync --all-groups

# Start PostgreSQL and Redis
docker compose up -d postgres redis

# Run the API
uv run uvicorn stip.main:app --reload --host 0.0.0.0 --port 8000
```

Open:

- API docs: http://localhost:8000/docs
- Liveness: http://localhost:8000/health
- Readiness: http://localhost:8000/ready

### Full stack via Compose

```bash
docker compose up --build
```

## Tooling

| Tool | Purpose | Command |
|------|---------|---------|
| Ruff | Lint + format | `uv run ruff check src tests` / `uv run ruff format src tests` |
| MyPy | Strict type checking | `uv run mypy` |
| Pytest | Unit / integration / e2e | `uv run pytest` |
| Alembic | Migrations | `uv run alembic upgrade head` |

Run unit tests with coverage:

```bash
uv run pytest tests/unit -q --cov=stip --cov-report=term-missing
```

Run integration tests (requires Postgres on `localhost:5432`):

```bash
docker compose up -d postgres
uv run pytest tests/integration -q -m integration
```

## Configuration

Settings are loaded from environment variables prefixed with `STIP_`.
See `.env.example` for the full list. Important defaults:

| Variable | Default |
|----------|---------|
| `STIP_DATABASE_URL` | `postgresql+asyncpg://stip:stip@localhost:5432/stip` |
| `STIP_REDIS_URL` | `redis://localhost:6379/0` |
| `STIP_ENVIRONMENT` | `local` |
| `STIP_API_PREFIX` | `/v1` |

## CI

GitHub Actions (`.github/workflows/ci.yml`) runs on pushes and pull requests to `main`:

1. Ruff lint and format check
2. MyPy (strict)
3. Unit tests with coverage gate
4. Integration tests against PostgreSQL 16

## Roadmap

Milestones are implemented one at a time:

1. Repository foundation (this commit)
2. Authentication (JWT, refresh tokens, RBAC, rate limiting)
3. Wallets
4. Transactions (credits, debits, refunds, reversals, idempotency)
5. Provider integrations
6. Kafka / transactional outbox
7. Webhooks (retries, DLQ)
8. Reconciliation
9. Infrastructure (Terraform, Kubernetes hardening)
10. Documentation (diagrams, threat model, deploy guides)

## License

MIT — see [LICENSE](LICENSE).
