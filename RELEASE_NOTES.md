# Release Notes

## 0.2.0 — 2026-07-28

First feature release after the foundation scaffold: wallets, ledger, providers,
and Kafka transactional outbox, plus an architecture polish pass.

### Added

- **Wallets API** — create/list/get/update/delete with minor-unit balances and status rules
- **Ledger / transactions API** — credits, debits, refunds, reversals with row locks,
  idempotency keys, and audit logs
- **Provider integrations** — NexusPay, OrbitClear, LedgerLink adapters with retries,
  timeouts, and idempotent callback storage
- **Transactional outbox** — domain events written with ledger posts; publisher worker
  relays to Redpanda/Kafka (`stip.transactions`)
- **Event consumers** — notification, analytics, and reconciliation consumer groups with
  retries and `stip.transactions.dlq`
- **Migrations** — Alembic revisions `0001`–`0004` (wallets, ledger, callbacks, outbox)
- **Compose** — Redpanda + `outbox-publisher` + `event-consumers` services
- **ADRs** — `docs/adr/0001`–`0006` documenting layering, outbox, providers, money,
  shared retry, and flush-only UoW
- **Docs** — architecture overview, sequence/ER updates, future abstractions note

### Changed

- Shared `RetryPolicy` / `with_retries` moved to `application/common/retry.py`
- Consumer handlers depend on `EventProjection` (logging sink in production; in-memory in tests)
- Provider callback HTTP wiring goes through `get_process_provider_callback`
- Audit actions use `AuditAction` / `AuditResourceType` enums
- README and layer READMEs aligned with implemented vs planned capabilities (Redis, JWT, e2e)

### Removed / cleaned

- Duplicate `ConsumerRetryPolicy` and unused `DlqRecord` / `DuplicateCallbackError`
- Test doubles relocated from production messaging packages into `tests/fakes.py`
- Production helper `build_callback_signature` removed from LedgerLink adapter

### Changed (verification pass)

- Kafka topic constants moved out of the domain into `application/messaging/constants.py`
- Domain event envelopes include `schema_version` (ADR 0007)
- README adds Engineering Decisions / Failure Scenarios and accurate readiness language
- Added end-to-end walkthrough, diagram pack, security/ops inventory, and 0.2.0 review report

### Upgrade notes

```bash
uv sync --all-groups
docker compose up -d postgres redis redpanda
uv run alembic upgrade head
```

Kafka bootstrap for local hosts: `STIP_KAFKA_BOOTSTRAP_SERVERS=localhost:19092`.

---

## 0.1.0 — 2026-07-28

Foundation: uv/FastAPI health endpoints, Postgres/Redis Compose, Ruff/MyPy/Pytest CI,
Alembic scaffold.
