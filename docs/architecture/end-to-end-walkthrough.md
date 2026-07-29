# End-to-End Walkthrough (Release 0.2.0)

This walkthrough uses **modules and classes that exist in the repository**.
Names such as `SettlementRecorder`, `MeridianPay`, or `TransactionService` are
**not** part of 0.2.0 — see the naming map at the end.

STIP currently has two related but **not yet joined** flows:

1. **Ledger money movement** (credits/debits/refunds/reversals) with transactional outbox
2. **Provider simulation** (outbound create + idempotent callback store)

Bridging provider callbacks into ledger settlement is deferred
([`future-abstractions.md`](future-abstractions.md)).

---

## Flow A — Synchronous ledger credit → outbox → consumers

### Success path

| Step | What happens | Module / class |
|------|----------------|----------------|
| 1 | Client `POST /v1/transactions/credits` with `Idempotency-Key` | `presentation/transactions.py` |
| 2 | Request-scoped DB session opens (commit-on-success UoW) | `infrastructure/dependencies.py` → `get_session` |
| 3 | `CreditWallet.execute` canonicalizes the idempotency key and hashes the request | `application/ledger/use_cases.py` → `CreditWallet`, `idempotency.py` |
| 4 | Wallet row locked `SELECT … FOR UPDATE` | `WalletRepository.get_by_id_for_update` / SQLAlchemy adapter |
| 5 | Domain posting applies credit invariants | `domain/ledger/posting.py` → `LedgerPoster.credit` |
| 6 | Persist ledger entry, wallet balances, idempotency snapshot, audit log | `_PostingUseCaseBase._persist_success` |
| 7 | Build business events and insert outbox rows **in the same session** | `domain/events/models.py` → `events_for_ledger_entry`; `OutboxRepository.add_many` |
| 8 | HTTP handler returns; session **commits** (ledger + outbox atomic) | `get_session` |
| 9 | Outbox worker polls unpublished rows and publishes | `workers/outbox_publisher.py` → `PublishOutboxBatch` + `KafkaEventPublisher` |
| 10 | Three consumer groups each receive the message | `workers/event_consumers.py` |
| 11 | Handlers record notification / analytics / reconciliation projections | `NotificationServiceHandler`, `AnalyticsServiceHandler`, `ReconciliationServiceHandler` via `ReliableEventDispatcher` |

Events emitted for a credit: `transaction.created` then `transaction.completed`
(past-tense facts after the post succeeded).

```mermaid
sequenceDiagram
    participant Client
    participant API as CreditWallet + get_session
    participant DB as PostgreSQL
    participant Relay as PublishOutboxBatch
    participant Broker as Redpanda
    participant N as stip-notifications
    participant A as stip-analytics
    participant R as stip-reconciliation

    Client->>API: POST /credits + Idempotency-Key
    API->>DB: ledger + wallet + idempotency + audit + outbox
    API->>DB: COMMIT
    API-->>Client: 201 TransactionResult
    Relay->>DB: list unpublished / mark published
    Relay->>Broker: stip.transactions
    Broker-->>N: fan-out
    Broker-->>A: fan-out
    Broker-->>R: fan-out
```

### Duplicate idempotency key (same payload)

| Step | Behavior | Evidence |
|------|----------|----------|
| Replay | Same key + same hash returns stored response (`idempotent_replay=true`) | `CreditWallet` / `_begin` |
| Conflict | Same key + different hash → `ConflictError` | unit ledger tests |

No second ledger row, no second outbox batch.

### Outbox publish failure path

| Step | Behavior | Module |
|------|----------|--------|
| Broker temporary error | `TemporaryPublishError` + `with_retries` | `PublishOutboxBatch`, `application/common/retry.py` |
| Attempts exhausted (row) | Publish DLQ envelope, mark outbox row published to stop loops | `PublishOutboxBatch` → `EventPublisher.publish_dlq` |
| Service restart | Unpublished rows remain until relay succeeds | `outbox_messages.published_at IS NULL` |

Publishing runs **only after** the HTTP transaction committed; the relay uses a
**separate** worker session (`workers/outbox_publisher.py` `_publish_once`).

### Consumer failure path

| Step | Behavior | Module |
|------|----------|--------|
| Handler raises | `ReliableEventDispatcher` retries with shared `RetryPolicy` | `application/messaging/dispatcher.py` |
| Exhausted | DLQ envelope to `stip.transactions.dlq` | `KafkaEventPublisher.publish_dlq` |
| Bad JSON | Decode failure logged; offset committed (poison-pill skip) | `KafkaEventConsumerWorker` |

Handlers depend on `EventProjection`, not Kafka — unit tests use `InMemoryProjection`
(`tests/fakes.py`).

---

## Flow B — Provider authorization + callback (simulated)

Providers in this repo: **NexusPay**, **OrbitClear**, **LedgerLink**
(not MeridianPay / FakeNorth / CobaltRail).

### Success path (outbound)

| Step | What happens | Module / class |
|------|----------------|----------------|
| 1 | Client `POST /v1/providers/{name}/payments` + `Idempotency-Key` | `presentation/providers.py` |
| 2 | Resolve adapter by name (content-based router) | `ProviderResolver` |
| 3 | Canonical request built | `ProviderPaymentRequest` |
| 4 | Retry gateway wraps HTTP adapter | `RetryingPaymentProvider` + `RetryPolicy` |
| 5 | Message translator → provider HTTP | e.g. `NexusPayAdapter.create_payment` |
| 6 | Timeout / 5xx / 429 → `TemporaryProviderError` (retried) | `infrastructure/providers/http.py` |
| 7 | Most 4xx → `PermanentProviderError` (**not** retried) | same |

Outbound provider calls do **not** mutate wallet balances in 0.2.0.

### Callback path (idempotent receiver)

| Step | What happens | Module / class |
|------|----------------|----------------|
| 1 | `POST /v1/providers/{name}/callbacks` | `presentation/providers.py` |
| 2 | Verify HMAC signature | adapter `verify_callback` |
| 3 | Parse → canonical `ProviderCallbackEvent` | adapter `parse_callback` |
| 4 | Lookup `(provider, event_id)` | `ProcessProviderCallback` + `ProviderCallbackRepository` |
| 5 | If present → `duplicate=true`, no insert | use case |
| 6 | Else persist row | unique constraint `uq_provider_callbacks_provider_event` |

**Important:** callbacks are stored only. They do **not** call `CreditWallet` /
`DebitWallet`. Duplicate callbacks therefore cannot create duplicate **financial**
effects today because no financial effect is applied on callback. The unique
constraint still prevents duplicate callback rows.

### Provider timeout path

| Behavior | Module |
|----------|--------|
| `httpx` timeout → `TemporaryProviderError` | `send_json` |
| Retried up to `STIP_PROVIDER_MAX_ATTEMPTS` with backoff/jitter | `RetryingPaymentProvider` / `with_retries` |
| Exhaustion surfaces to API as 503 | `presentation/providers.py` `_map_provider_error` |

There is no separate provider “dead-letter table”; exhausted outbound retries fail
the request. Kafka DLQ applies to **outbox/consumer** messaging, not provider HTTP.

---

## Naming map (review checklist → this repo)

| Checklist name | Actual 0.2.0 equivalent |
|----------------|-------------------------|
| `ProviderCatalog` | `ProviderResolver` |
| `PaymentProviderPort` | `PaymentProvider` (Protocol) |
| `TransactionService` | `CreditWallet` / `DebitWallet` / `RefundTransaction` / `ReverseTransaction` |
| `SettlementRecorder` | **Not implemented** (deferred callback→ledger bridge) |
| `UnitOfWork` | Implicit via `get_session` + flush-only repos ([ADR 0006](../adr/0006-flush-only-repositories.md)) |
| `IntegrationEvent` | `DomainEvent` |
| `OutboxRelay` | `PublishOutboxBatch` (+ worker) |
| `DeadLetterRepository` | DLQ via `EventPublisher.publish_dlq` → Kafka topic (no DB repo) |
| `MeridianPay` / etc. | NexusPay / OrbitClear / LedgerLink |

---

## Dual-write summary

| Concern | Status in 0.2.0 |
|---------|-----------------|
| Ledger + outbox same DB transaction | Yes |
| Publish only after commit | Yes (async worker) |
| Provider payment + wallet same transaction | No (disconnected by design for now) |
| Callback + wallet settlement atomic | No (callback store-only) |
