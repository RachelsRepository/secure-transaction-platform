# Secure Transaction Integration Platform (STIP)

This project was created to demonstrate how I approach the design of
transaction-oriented backend systems rather than to recreate a commercial payment
platform. It focuses on architectural boundaries, asynchronous workflows,
transactional integrity, idempotent event processing, and production-style
engineering practices through a fully independent implementation.

Portfolio backend that models a **wallet ledger** and **simulated payment-provider
integrations**, with a **transactional outbox** for reliable event publication.

Built with **Python 3.13**, **FastAPI**, **SQLAlchemy**, **PostgreSQL**, **Redis**
(Compose-provisioned; **Redis-distributed fixed-window rate limiting**), **Kafka/Redpanda**,
**Docker Compose**, a **fictional NexusPay HTTP provider**, and **GitHub Actions**.
Terraform/Kubernetes packaging is planned, not shipped.

> Entirely original. Fictional providers and synthetic domain models only.
> No proprietary code, APIs, schemas, or business logic from any employer.

## What problem does this solve?

Demonstrate how a payments-adjacent service can:

- Mutate balances safely (locks, idempotency, audit)
- Integrate heterogeneous provider HTTP APIs behind one port
- Publish domain events without dual-write loss (outbox)
- Process events at-least-once with retries and a dead-letter topic

It is a **verified reference implementation** with a **production-inspired
architecture**, intended to demonstrate wallet ledger, outbox, and provider
integration patterns — not a certified or regulator-approved production platform.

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

```mermaid
flowchart TB
  Client([API / JWT client]) --> API[stip-api FastAPI]
  API --> PG[(PostgreSQL<br/>ledger · journals · outbox · idempotency)]
  API --> Redis[(Redis<br/>distributed rate limits)]
  API --> Prov[fictional-provider]
  Prov -.->|HMAC callbacks| API
  Migrate[migrate one-shot] --> PG
  Outbox[outbox-publisher] --> PG
  Outbox --> RP[[Redpanda]]
  Consumers[event-consumers] --> RP
  Consumers --> PG
  Recon[reconciliation] --> PG
  Recon --> Prov
```

Service boundaries: the API mutates money only through use cases and PostgreSQL
transactions; the outbox publisher is the sole Kafka producer for committed
events; consumers apply durable `(consumer_name, event_id)` idempotency;
reconciliation settles missing provider callbacks without bypassing tenant
ownership.

More diagrams: [`docs/architecture/diagrams.md`](docs/architecture/diagrams.md) ·
Overview: [`docs/architecture/overview.md`](docs/architecture/overview.md) ·
ADRs: [`docs/adr/`](docs/adr/) ·
Walkthrough: [`docs/architecture/end-to-end-walkthrough.md`](docs/architecture/end-to-end-walkthrough.md)

## Engineering decisions demonstrated

- **Double-entry journals** — balanced postings for credits/debits/refunds/reversals/transfers/holds
- **JWT bearer auth** — issuer/audience/exp/nbf validation with scope-based authorization
- **Hard tenant isolation** — JWT ``tenant_id`` is the ownership boundary; wallet IDs alone never authorize; cross-tenant transfers are forbidden
- **Provider adapter boundary** — `PaymentProvider` port; NexusPay / OrbitClear / LedgerLink adapters
- **Canonical payment model** — `ProviderPaymentRequest` / `ProviderPaymentResult` / `ProviderCallbackEvent`
- **Timeout and retry classification** — temporary vs permanent errors; capped exponential backoff + jitter
- **Idempotent callbacks with settlement** — verify HMAC, persist receipt, capture/release/refund linked intents (tenant from persisted intent, never callback payload)
- **Transactional outbox** — ledger + `outbox_messages` in one PostgreSQL transaction
- **At-least-once broker delivery** — worker publish after commit; consumers may see duplicates
- **Durable consumer idempotency** — `(consumer_name, event_id)` in PostgreSQL; effectively-once side effects
- **Publish/ack ambiguity recovery** — one-shot local fault injection proves crash after Kafka ack before outbox `PUBLISHED` is safe
- **Dead-letter handling** — `stip.transactions.dlq` for exhausted publish/handler failures
- **Independent event handlers** — notification / analytics / reconciliation via separate consumer groups
- **Reconciliation worker** — trusted internal identity; classifies open payment intents vs provider state and settles missing callbacks
- **Observability** — `/health/live` (process), `/health/ready` (Postgres + Redis + Kafka), `/metrics`, request IDs, optional OpenTelemetry
- **Redis-distributed rate limiting** — atomic fixed-window Lua INCR/EXPIRE; fail-closed on Redis outage for mutations; fail-open for GETs
- **Production config fail-closed** — rejects placeholder JWT/webhook secrets, default DB creds, wildcard trusted hosts, debug, auth-disabled, outbox crash injection
- **Automated chaos/recovery** — Compose-backed suite including publish/ack crash and tenant isolation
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

## Intentionally simplified / limitations

- Fictional provider HTTP service is for local/Compose/e2e only (not a real PSP)
- Delivery is **at-least-once** at the broker with **idempotent consumers** and
  **effectively-once financial effects** — not broker-level exactly-once
- Consumer sinks remain log/projection oriented (not full product UIs)
- PostgreSQL RLS is not enabled; isolation is enforced at JWT + repository boundaries
- OpenTelemetry is optional (`STIP_OTEL_ENABLED`) and defaults off
- **Real-money deployment requires independent security assessment, penetration
  testing, compliance review, infrastructure review, key-management review,
  incident-response readiness, operational ownership, and controlled rollout**
- Not certified, regulator-approved, or turnkey production-deployed

### Tenant isolation model

- Source of truth: verified JWT ``tenant_id`` claim (never request-body tenant IDs)
- Wallet ``owner_id`` equals the creating tenant; wallet UUID alone is insufficient
- Cross-tenant transfers are **forbidden** (no privileged clearing workflow shipped)
- Callbacks resolve ownership from the persisted payment intent / wallet association
- ``admin`` unlocks `/v1/admin/*` operational routes; it does **not** bypass wallet tenancy
- Idempotency keys are scoped by tenant (actor_id forced to tenant_id on money APIs)

### Delivery semantics

| Layer | Guarantee |
|-------|-----------|
| Kafka/Redpanda | at-least-once |
| Outbox publish | at-least-once (ack-before-mark crash → republish) |
| Consumers | durable idempotency on `(consumer_name, event_id)` |
| Ledger / journals / callbacks | effectively-once financial effects |

## What should be built next?

DLQ replay CLI, Terraform/K8s packaging, Redis-backed session options.
See [`docs/architecture/future-abstractions.md`](docs/architecture/future-abstractions.md).
Verification notes: [`docs/architecture/release-0.2.0-review.md`](docs/architecture/release-0.2.0-review.md).

## Repository layout

```text
src/stip/
  domain/            # Entities, value objects, domain services
  application/       # Use cases, ports, shared retry
  infrastructure/    # Adapters + DI helpers
  presentation/      # HTTP API
  workers/           # migrate, outbox publisher, event consumers, reconciliation
  fictional_provider/# Local NexusPay-shaped HTTP simulator
alembic/             # Schema migrations
docs/                # ADRs, sequences, architecture notes
tests/unit|integration|e2e|chaos/
  support/           # Compose wait helpers (no keep-alive after restarts)
RELEASE_NOTES.md
```

## Prerequisites

- Python 3.13+
- [uv](https://docs.astral.sh/uv/) 0.12+
- Docker and Docker Compose

## How to run locally

Clean Compose startup (migrations run automatically via the `migrate` service):

```bash
cp .env.example .env
uv sync --all-groups
docker compose down -v --remove-orphans
docker compose up -d --build
```

Services: postgres, redis, redpanda, fictional-provider, migrate (one-shot), api,
outbox-publisher, event-consumers, reconciliation.

- API docs: http://localhost:8000/docs
- Liveness: http://localhost:8000/health/live
- Readiness: http://localhost:8000/health/ready (Postgres + Redis + Kafka)
- Metrics: http://localhost:8000/metrics
- Fictional provider: http://localhost:8090/health/live
- Redis (host): `localhost:16379`
- PostgreSQL (host): `localhost:15432` (Compose network still uses `postgres:5432`)

Operability notes: [`docs/architecture/operability.md`](docs/architecture/operability.md).

### Local API without full Compose

```bash
docker compose up -d postgres redis redpanda fictional-provider
# still prefer migrate service, or:
uv run python -m stip.workers.migrate
uv run uvicorn stip.main:app --reload --host 0.0.0.0 --port 8000
```

Point `STIP_NEXUSPAY_BASE_URL=http://localhost:8090`,
`STIP_REDIS_URL=redis://localhost:16379/0`, and
`STIP_DATABASE_URL=postgresql+asyncpg://stip:stip@localhost:15432/stip`
when using Compose-mapped ports.

### Auth (fictional local credentials)

```bash
curl -s http://localhost:8000/v1/auth/token \
  -H 'content-type: application/json' \
  -d '{"client_id":"stip-local-client","client_secret":"stip-local-secret","tenant_id":"11111111-1111-1111-1111-111111111111"}'
```

Use `Authorization: Bearer <token>` on wallet/transaction/hold/payment routes.
Scopes include `wallet:read|write|credit|debit|transfer|refund|reversal|hold`,
`provider:write`, and `admin`. Wallet ownership always follows JWT `tenant_id`.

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

### Duplicate callbacks / settlement

`ProcessProviderCallback` verifies HMAC, looks up `(provider, event_id)`, and
returns `duplicate=true` for replays. When a `payment_intents` row matches the
external payment id, succeeded callbacks capture holds (or debit), failed
callbacks release holds, and refund callbacks credit/refund the wallet. Unknown
callbacks are retained without mutating balances.

### Transactional outbox

Ledger use cases write `outbox_messages` in the **same** DB transaction as the
ledger entry. After commit, `PublishOutboxBatch` publishes to `stip.transactions`.
Details: [`docs/sequences/outbox-kafka.md`](docs/sequences/outbox-kafka.md),
[ADR 0002](docs/adr/0002-transactional-outbox.md).

## How to run tests

Exact local acceptance gate (Compose stack must be healthy for e2e/chaos):

```bash
uv sync --frozen --all-groups
uv run ruff format --check src tests
uv run ruff check src tests
uv run mypy
uv run pytest tests/unit -q --cov=stip --cov-fail-under=80
uv run pytest tests/integration -q -m integration
uv run pytest tests/e2e tests/chaos -m "e2e or chaos" -q
```

The combined e2e/chaos suite covers money lifecycle, live fictional-provider
settlement, Redis/Postgres readiness outages, API restart recovery (including a
five-cycle restart test with bounded live→ready polling), publish/ack ambiguity
after a real Kafka acknowledgment, and the HTTP tenant-isolation matrix.

Financial invariant SQL (against Compose Postgres after the suite):

```bash
docker compose exec -T postgres psql -U stip -d stip -v ON_ERROR_STOP=1 -c "
SELECT COUNT(*) AS unbalanced FROM (
  SELECT journal_id FROM journal_postings
  GROUP BY journal_id
  HAVING SUM(CASE WHEN direction='debit' THEN amount_minor ELSE -amount_minor END) <> 0
) bad;
"
```

Expect zero unbalanced journals, matching total debits/credits, zero negative
balances, zero duplicate journals/callbacks/consumer effects, and zero
unpublished outbox rows. CI re-runs an expanded invariant script after e2e/chaos.

## Implemented APIs

### Wallets (`/v1/wallets`)

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/v1/wallets` | Create wallet |
| `GET` | `/v1/wallets?owner_id=` | List by owner |
| `GET` | `/v1/wallets/{id}` | Get |
| `PATCH` | `/v1/wallets/{id}` | Update status |
| `DELETE` | `/v1/wallets/{id}` | Delete closed zero-balance wallet |

Balances are integer **minor units**. Ownership is the JWT ``tenant_id``.

### Transactions (`/v1/transactions`)

Mutating endpoints require `Idempotency-Key`. Posts lock the wallet row and commit
ledger + idempotency + audit + outbox atomically ([ADR 0006](docs/adr/0006-flush-only-repositories.md)).

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/v1/transactions/credits` | Credit |
| `POST` | `/v1/transactions/debits` | Debit |
| `POST` | `/v1/transactions/refunds` | Refund a debit |
| `POST` | `/v1/transactions/reversals` | Full reversal |
| `POST` | `/v1/transactions/transfers` | Atomic wallet-to-wallet transfer |
| `GET` | `/v1/transactions/{id}` | Get entry |
| `GET` | `/v1/wallets/{id}/transactions` | List history |

### Holds (`/v1/holds`)

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/v1/holds` | Place hold (available → pending + journal) |
| `POST` | `/v1/holds/{id}/capture` | Capture full/partial hold |
| `POST` | `/v1/holds/{id}/release` | Release remaining hold |

### Payments (`/v1/payments`)

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/v1/payments` | Submit payment intent (optional hold + provider create) |

### Auth (`/v1/auth`)

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/v1/auth/token` | Issue local-dev JWT (fictional client credentials) |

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
| `STIP_REDIS_URL` | `redis://localhost:6379/0` |
| `STIP_KAFKA_BOOTSTRAP_SERVERS` | `localhost:19092` |
| `STIP_ENVIRONMENT` | `local` |
| `STIP_API_PREFIX` | `/v1` |
| `STIP_AUTH_ENABLED` | `true` |
| `STIP_JWT_*` / `STIP_AUTH_CLIENT_*` | local-dev defaults in `.env.example` |
| `STIP_RATE_LIMIT_*` | enabled with per-path mutation limits |
| `STIP_OUTBOX_CRASH_AFTER_ACK_PATH` | unset/disabled; local one-shot fault injection only |
| `STIP_OTEL_ENABLED` | `false` |

## CI

GitHub Actions workflow [`.github/workflows/ci.yml`](.github/workflows/ci.yml)
on `main` / PRs:

- **quality** — Ruff, MyPy, unit coverage gate (≥80%)
- **integration** — PostgreSQL 16 + Redis service containers
- **runtime** — Docker Compose full stack, integration against Compose ports,
  e2e + chaos (including tenant isolation and publish/ack ambiguity),
  financial-invariant SQL checks, second clean volume cycle, teardown

Remote workflow status is only green after a successful Actions run on the
pushed commit. Local acceptance does **not** imply remote CI has passed.

## Production-readiness status

| Gate | Status |
|------|--------|
| Portfolio / recruiter demonstration | Ready — architecture, invariants, and tests are documented and runnable |
| Local engineering acceptance | Verified — unit, integration, e2e/chaos, Compose clean cycles, financial SQL |
| Remote GitHub Actions verification | Pending until the workflow runs green after push |
| Real-money production readiness | **Not claimed** — requires independent security/pen-test, compliance, KMS/secrets, monitoring/IR ownership, and controlled rollout |

Classification: **YES WITH CONDITIONS** for processing real financial
transactions only after those external gates complete. This repository is a
production-**style** reference implementation, not an unconditionally
production-ready or certified payment system.

## Roadmap

1. ~~Repository foundation~~ · ~~Wallets~~ · ~~Transactions~~ · ~~Providers~~ · ~~Kafka outbox~~
2. ~~Double-entry journals / holds / transfers~~ · ~~JWT scopes~~ · ~~callback settlement~~
3. ~~Compose migrate + workers~~ · ~~metrics / health aliases~~ · ~~reconciliation worker~~
4. ~~Redis-backed rate limits~~ · ~~full readiness~~ · ~~fictional provider~~ · ~~chaos suite~~
5. DLQ replay tooling
6. Terraform / Kubernetes packaging
7. Threat model and deploy runbooks

## Security & operability

[`docs/architecture/security-and-operability.md`](docs/architecture/security-and-operability.md)

## License

MIT — see [LICENSE](LICENSE).
