# Secure Transaction Integration Platform (STIP)

This project was created to demonstrate how I approach the design of
transaction-oriented backend systems rather than to recreate a commercial payment
platform. It focuses on architectural boundaries, asynchronous workflows,
transactional integrity, idempotent event processing, and production-style
engineering practices through a fully independent implementation.

Portfolio backend that models a **wallet ledger** and **simulated payment-provider
integrations**, with a **transactional outbox** for reliable event publication.

Built with **Python 3.13**, **FastAPI**, **SQLAlchemy**, **PostgreSQL**, **Redis**
(Compose-provisioned; app usage planned), **Kafka/Redpanda**, **Docker Compose**,
and **GitHub Actions**. Terraform/Kubernetes packaging is planned, not shipped.

> Entirely original. Fictional providers and synthetic domain models only.
> No proprietary code, APIs, schemas, or business logic from any employer.

## What problem does this solve?

Demonstrate how a payments-adjacent service can:

- Mutate balances safely (locks, idempotency, audit)
- Integrate heterogeneous provider HTTP APIs behind one port
- Publish domain events without dual-write loss (outbox)
- Process events at-least-once with retries and a dead-letter topic

It is **production-style** learning software — not a claim of production certification.

## Architectural principles

Clean Architecture with dependency inversion ([ADR 0001](docs/adr/0001-clean-architecture.md)):

```text
Presentation (FastAPI)
        ↓
Application (use cases + ports)
        ↓
      Domain
        ↑
Infrastructure (Postgres, Kafka, provider HTTP, config)
```

Diagrams: [`docs/architecture/diagrams.md`](docs/architecture/diagrams.md) ·
Overview: [`docs/architecture/overview.md`](docs/architecture/overview.md) ·
ADRs: [`docs/adr/`](docs/adr/) ·
Walkthrough: [`docs/architecture/end-to-end-walkthrough.md`](docs/architecture/end-to-end-walkthrough.md)

## Engineering decisions demonstrated

- **Provider adapter boundary** — `PaymentProvider` port; NexusPay / OrbitClear / LedgerLink adapters
- **Canonical payment model** — `ProviderPaymentRequest` / `ProviderPaymentResult` / `ProviderCallbackEvent`
- **Timeout and retry classification** — temporary vs permanent errors; capped exponential backoff + jitter
- **Idempotent callbacks** — application check + DB unique `(provider, event_id)`
- **Transactional outbox** — ledger + `outbox_messages` in one PostgreSQL transaction
- **At-least-once event delivery** — worker publish after commit; consumer retries
- **Dead-letter handling** — `stip.transactions.dlq` for exhausted publish/handler failures
- **Independent event handlers** — notification / analytics / reconciliation via separate consumer groups
- **Reconciliation-oriented design** — dedicated handler channel for completed/refunded facts
- **Explicit ADRs** — layering, outbox, providers, money, retry, UoW, schema version

## Failure scenarios demonstrated

| Scenario | How it is shown |
|----------|-----------------|
| Provider timeout | `TemporaryProviderError` from `httpx` timeout; retried |
| Temporary provider failure | HTTP 429/5xx → retry (`test_provider_retry`, adapters) |
| Permanent provider failure | HTTP 4xx → **no** retry |
| Duplicate callback | Second POST returns `duplicate=true`; one DB row |
| Exhausted provider retries | Request fails after max attempts (API 503 for temporary) |
| Outbox publish failure | Row attempts increment; DLQ after max publish attempts |
| Consumer failure | Handler retries then DLQ envelope |
| DLQ routing | `EventPublisher.publish_dlq` → `stip.transactions.dlq` |
| Restart with pending outbox | Unpublished rows (`published_at` null) remain for relay |

## Intentionally simplified

- Provider callbacks **do not** settle wallet balances yet (store-only)
- Consumer “services” log / in-memory projections (not full products)
- No JWT auth, rate limits, tracing, metrics, or DLQ replay CLI yet
- Redis is available in Compose but unused by application code
- Delivery is **at-least-once**, not exactly-once

## What should be built next?

See roadmap below and [`docs/architecture/future-abstractions.md`](docs/architecture/future-abstractions.md).
Verification notes: [`docs/architecture/release-0.2.0-review.md`](docs/architecture/release-0.2.0-review.md).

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

## How to run locally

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

### Enable Kafka / Redpanda

Compose service `redpanda` advertises `localhost:19092` externally.
Set `STIP_KAFKA_BOOTSTRAP_SERVERS=localhost:19092` (see `.env.example`).

```bash
uv run python -m stip.workers.outbox_publisher
uv run python -m stip.workers.event_consumers
# or: docker compose up --build
```

### How provider simulations work

Adapters under `infrastructure/providers/` translate canonical models to fictional
HTTP shapes. Point base URLs at mock servers or use unit tests with
`httpx.MockTransport`. Callbacks require the provider’s HMAC header scheme.

### Duplicate callbacks

`ProcessProviderCallback` looks up `(provider, event_id)`. Duplicates return
`duplicate=true` without inserting again. PostgreSQL enforces
`uq_provider_callbacks_provider_event`.

### Transactional outbox

Ledger use cases write `outbox_messages` in the **same** DB transaction as the
ledger entry. After commit, `PublishOutboxBatch` publishes to `stip.transactions`.
Details: [`docs/sequences/outbox-kafka.md`](docs/sequences/outbox-kafka.md),
[ADR 0002](docs/adr/0002-transactional-outbox.md).

## How to run tests

```bash
uv run ruff check src tests && uv run ruff format --check src tests
uv run mypy
uv run pytest tests/unit -q --cov=stip --cov-fail-under=80

docker compose up -d postgres
uv run pytest tests/integration -q -m integration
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

### Providers (`/v1/providers`)

Simulated: **NexusPay**, **OrbitClear**, **LedgerLink**
([ADR 0003](docs/adr/0003-provider-ports-adapters.md)).

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/v1/providers` | List |
| `POST` | `/v1/providers/{name}/payments` | Create (retries + timeouts) |
| `GET` | `/v1/providers/{name}/payments/{id}` | Fetch |
| `POST` | `/v1/providers/{name}/callbacks` | Idempotent webhook receiver |

### Events

| Event | Topic |
|-------|-------|
| `transaction.created` / `transaction.completed` / `refund.completed` | `stip.transactions` |
| Exhausted publish/handler failures | `stip.transactions.dlq` |

Envelopes include `schema_version` ([ADR 0007](docs/adr/0007-event-schema-versioning.md)).

## Configuration

`STIP_`-prefixed settings — see `.env.example` (safe sample values only).

| Variable | Default |
|----------|---------|
| `STIP_DATABASE_URL` | `postgresql+asyncpg://stip:stip@localhost:5432/stip` |
| `STIP_REDIS_URL` | `redis://localhost:6379/0` (provisioned; unused by app) |
| `STIP_KAFKA_BOOTSTRAP_SERVERS` | `localhost:19092` |
| `STIP_ENVIRONMENT` | `local` |
| `STIP_API_PREFIX` | `/v1` |

## CI

GitHub Actions on `main`: Ruff, MyPy, unit coverage gate, integration against PostgreSQL 16.

## Roadmap

1. ~~Repository foundation~~ · ~~Wallets~~ · ~~Transactions~~ · ~~Providers~~ · ~~Kafka outbox~~
2. Callback → ledger settlement bridge
3. Authentication (JWT, refresh, RBAC) + rate limiting
4. Durable consumer sinks + reconciliation reports
5. Webhooks (outbound delivery) + DLQ replay tooling
6. Terraform / Kubernetes packaging
7. Threat model and deploy runbooks

## Security & operability

[`docs/architecture/security-and-operability.md`](docs/architecture/security-and-operability.md)

## License

MIT — see [LICENSE](LICENSE).
