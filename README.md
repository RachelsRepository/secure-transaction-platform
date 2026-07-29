# Secure Transaction Integration Platform (STIP)

Production-style backend portfolio project demonstrating secure APIs, wallet ledger
processing, fictional provider integrations, transactional outbox messaging,
observability foundations, and cloud-native packaging.

Built with **Python 3.13**, **FastAPI**, **SQLAlchemy**, **PostgreSQL**, **Redis**
(provisioned; usage planned), **Kafka/Redpanda**, **Docker Compose**, and
**GitHub Actions**. Terraform/Kubernetes packaging is on the roadmap.

> Entirely original. Fictional providers and synthetic domain models only.
> No proprietary code, APIs, schemas, or business logic from any employer.

## Architecture

Clean Architecture with dependency inversion (see [ADR 0001](docs/adr/0001-clean-architecture.md)):

```text
Presentation (FastAPI)
        ↓
Application (use cases + ports)
        ↓
      Domain
        ↑
Infrastructure (Postgres, Kafka, provider HTTP, config)
```

Domain and application stay free of framework imports. Composition lives in
`src/stip/infrastructure/dependencies.py`, `src/stip/main.py`, and workers.

Overview diagram: [`docs/architecture/overview.md`](docs/architecture/overview.md) ·
ADRs: [`docs/adr/`](docs/adr/)

## Repository layout

```text
src/stip/
  domain/            # Entities, value objects, domain services
  application/       # Use cases, ports, shared retry
  infrastructure/    # Adapters + DI helpers
  presentation/      # HTTP API
  workers/           # Outbox publisher + event consumers
alembic/             # Schema migrations
docs/                # ADRs, sequences, architecture notes
tests/unit|integration|e2e/
RELEASE_NOTES.md
```

## Prerequisites

- Python 3.13+
- [uv](https://docs.astral.sh/uv/) 0.12+
- Docker and Docker Compose

## Quick start

```bash
cp .env.example .env
uv sync --all-groups
docker compose up -d postgres redis redpanda
uv run alembic upgrade head
uv run uvicorn stip.main:app --reload --host 0.0.0.0 --port 8000
```

- API docs: http://localhost:8000/docs
- Liveness: http://localhost:8000/health
- Readiness: http://localhost:8000/ready

### Messaging workers

```bash
uv run python -m stip.workers.outbox_publisher
uv run python -m stip.workers.event_consumers
```

### Full stack

```bash
docker compose up --build
```

## Implemented APIs

### Wallets (`/v1/wallets`)

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/v1/wallets` | Create wallet |
| `GET` | `/v1/wallets?owner_id=` | List by owner |
| `GET` | `/v1/wallets/{id}` | Get |
| `PATCH` | `/v1/wallets/{id}` | Update status |
| `DELETE` | `/v1/wallets/{id}` | Delete closed zero-balance wallet |

Balances are integer **minor units**. Owners are UUIDs until the auth milestone.

### Transactions (`/v1/transactions`)

Mutating endpoints require `Idempotency-Key`. Posts lock the wallet row and commit
ledger + idempotency + audit + outbox atomically ([ADR 0006](docs/adr/0006-flush-only-repositories.md)).

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/v1/transactions/credits` | Credit |
| `POST` | `/v1/transactions/debits` | Debit |
| `POST` | `/v1/transactions/refunds` | Refund a debit |
| `POST` | `/v1/transactions/reversals` | Full reversal |
| `GET` | `/v1/transactions/{id}` | Get entry |
| `GET` | `/v1/wallets/{id}/transactions` | List history |

Diagrams: [`docs/sequences/transactions.md`](docs/sequences/transactions.md) ·
ER: [`docs/database/ledger.md`](docs/database/ledger.md)

### Providers (`/v1/providers`)

Fictional: **NexusPay**, **OrbitClear**, **LedgerLink**
([ADR 0003](docs/adr/0003-provider-ports-adapters.md)).

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/v1/providers` | List |
| `POST` | `/v1/providers/{name}/payments` | Create (retries + timeouts) |
| `GET` | `/v1/providers/{name}/payments/{id}` | Fetch |
| `POST` | `/v1/providers/{name}/callbacks` | Idempotent webhook receiver |

Callbacks are stored idempotently today; wallet credit bridging is planned.

### Events (outbox → Kafka)

| Event | Topic |
|-------|-------|
| `transaction.created` / `transaction.completed` / `refund.completed` | `stip.transactions` |
| Exhausted publish/handler failures | `stip.transactions.dlq` |

Details: [`docs/sequences/outbox-kafka.md`](docs/sequences/outbox-kafka.md) ·
[ADR 0002](docs/adr/0002-transactional-outbox.md)

## Tooling

| Tool | Command |
|------|---------|
| Ruff | `uv run ruff check src tests` / `uv run ruff format src tests` |
| MyPy (strict) | `uv run mypy` |
| Unit tests + coverage | `uv run pytest tests/unit -q --cov=stip --cov-fail-under=80` |
| Integration | `docker compose up -d postgres && uv run pytest tests/integration -q -m integration` |
| Alembic | `uv run alembic upgrade head` |

## Configuration

Environment variables use the `STIP_` prefix. See `.env.example`.

| Variable | Default |
|----------|---------|
| `STIP_DATABASE_URL` | `postgresql+asyncpg://stip:stip@localhost:5432/stip` |
| `STIP_REDIS_URL` | `redis://localhost:6379/0` (Compose provisioned; app usage planned) |
| `STIP_KAFKA_BOOTSTRAP_SERVERS` | `localhost:19092` |
| `STIP_ENVIRONMENT` | `local` |
| `STIP_API_PREFIX` | `/v1` |

## CI

GitHub Actions on `main`: Ruff, MyPy, unit coverage gate, integration against PostgreSQL 16.

## Roadmap

1. ~~Repository foundation~~
2. Authentication (JWT, refresh, RBAC, rate limiting)
3. ~~Wallets~~ · ~~Transactions~~ · ~~Providers~~ · ~~Kafka outbox~~
4. Webhooks (durable outbound delivery) + callback → ledger bridge
5. Reconciliation jobs beyond consumer stubs
6. Redis-backed rate limiting / sessions
7. Terraform / Kubernetes hardening
8. Threat model and deploy runbooks

## License

MIT — see [LICENSE](LICENSE).
