# Release 0.2.0 Portfolio Verification Review

- **Reviewed revision:** `7c02cc3` plus this verification commit
- **Note:** Checklist referenced commit `9a3bf7d` (not present in this repository). HEAD at review start was `7c02cc3`.
- **Release:** 0.2.0
- **Date:** 2026-07-28
- **Quality gate (verification):** 87 unit tests passed · ~81% coverage · ruff clean · mypy strict clean

## Executive summary

STIP 0.2.0 is a credible **production-style** portfolio backend: Clean Architecture
boundaries hold, ledger posts use a transactional outbox, fictional providers
demonstrate EIP patterns with retry classification, and documentation now matches
implemented behavior without overstating readiness.

The largest product gap is intentional: **provider callbacks do not settle wallets**.
Naming in an external checklist (`SettlementRecorder`, `MeridianPay`, …) maps to
different real types — see the walkthrough naming map.

## Architecture strengths

| Strength | Evidence |
|----------|----------|
| Domain free of infra imports | `src/stip/domain/**` |
| Application depends on Protocols | `application/*/ports.py` |
| Flush-only repos + session UoW | ADR 0006, `get_session` |
| Atomic ledger + outbox | `_persist_success` + `OutboxRepository` |
| Publish after commit | `workers/outbox_publisher.py` |
| Kafka topics outside domain | `application/messaging/constants.py` |
| Handlers Kafka-agnostic | `EventProjection` + in-memory fakes |

## Remaining risks

| Finding | Severity | Status | Evidence | Recommendation |
|---------|----------|--------|----------|----------------|
| Provider callbacks do not create ledger effects | High | Documented | `ProcessProviderCallback` | Next milestone: callback → `CreditWallet`/`DebitWallet` with external id idempotency |
| Dual system of record (provider HTTP vs wallet) | High | Documented | Separate APIs | Bridge via use case; keep outbox for events |
| Consumer projections are log/list sinks | Medium | Documented | `LoggingEventProjection` | Replace with metrics/queue adapters |
| Poison-pill Kafka messages commit offset without DLQ | Medium | Documented | `KafkaEventConsumerWorker` | Optionally DLQ undecodable payloads |
| No formal `UnitOfWork` type | Low | Deferred | ADR 0006 | Optional `LedgerUnitOfWork` |
| Checklist names ≠ code names | Low | Documented | walkthrough map | Keep real names; avoid fake renames |

## Code-quality findings

| Finding | Severity | Status | Evidence | Recommendation |
|---------|----------|--------|----------|----------------|
| Topic constants removed from domain | Medium | Fixed | `domain/events/models.py` | Keep routing in messaging constants |
| `schema_version` on envelopes | Low | Fixed | `DomainEvent.to_message` | ADR 0007 for dual-read later |
| Presentation no longer constructs callback repo | Medium | Fixed (0.2.0) | `get_process_provider_callback` | Keep DI in dependencies |
| `pending_balance_minor` unused | Low | Documented | wallet domain | Hold/capture milestone |

## Documentation findings

| Finding | Severity | Status | Evidence | Recommendation |
|---------|----------|--------|----------|----------------|
| README overstated Redis/JWT/TF/K8s as built | Medium | Fixed | README | Mark planned vs implemented |
| External checklist assumed MeridianPay flow | Medium | Documented | walkthrough | Use NexusPay/OrbitClear/LedgerLink |
| Missing failure-scenario portfolio section | Medium | Fixed | README | Keep scenarios test-backed only |

## Test findings

| Finding | Severity | Status | Evidence | Recommendation |
|---------|----------|--------|----------|----------------|
| Permanent failures not retried | — | Covered | `test_provider_retry.py` | Keep |
| Duplicate callbacks idempotent | — | Covered | `test_provider_callbacks.py` | Keep |
| Outbox DLQ after max attempts | — | Covered | `test_messaging.py` | Keep |
| Consumer DLQ after handler failures | — | Covered | `test_messaging.py` | Keep |
| No settlement rollback test (feature absent) | Medium | Documented | N/A | Add when bridge lands |
| Consumer idempotency for side effects | Medium | Documented | handlers append lists | Needed when sinks become durable |

## Security findings

See [`security-and-operability.md`](security-and-operability.md).

| Finding | Severity | Status | Evidence | Recommendation |
|---------|----------|--------|----------|----------------|
| No authn/authz on `/v1` | High | Planned | wallets `owner_id` | Auth milestone |
| Secrets via env only | Medium | Partial | Settings | Document; vault later |
| HMAC callbacks implemented | — | Implemented | adapters | Keep |

## Operational findings

| Finding | Severity | Status | Evidence | Recommendation |
|---------|----------|--------|----------|----------------|
| Health/ready present | — | Implemented | `presentation/health.py` | Extend with Kafka check optionally |
| No DLQ replay CLI | Medium | Planned | — | Add worker tool |
| No metrics/tracing | Medium | Planned | — | OTel later |
| No circuit breaker | Low | Planned | retries only | After auth |

## Recommended next milestone

1. **Callback → ledger bridge** with idempotent settlement (closes dual-write story)
2. Authn (JWT) + authorization on mutating routes
3. Durable consumer sinks + reconciliation reports
4. DLQ replay tooling and runbook

## Deferred abstractions

Documented in [`future-abstractions.md`](future-abstractions.md):
`LedgerUnitOfWork`, projection adapters, hold/capture, outbound webhook outbox.

## Portfolio talking points

1. Transactional outbox prevents DB/broker dual-write loss for ledger events
2. Temporary vs permanent provider error classification with capped retries
3. Idempotent webhook receiver enforced in app **and** unique DB constraint
4. Clean Architecture boundaries verified (domain/application import hygiene)
5. Honest docs: at-least-once, simulated providers, deferred settlement bridge
6. ADRs capture decisions reviewers can discuss in interviews

## Naming decisions (checklist)

| Name | Verdict |
|------|---------|
| `ProviderResolver` | Keep (clear CBR); alias to “catalog” only in docs |
| `PaymentProvider` | Keep (Protocol port) |
| `PublishOutboxBatch` | Prefer over inventing `OutboxRelay` type rename |
| `DomainEvent` | Keep; `IntegrationEvent` alias unnecessary |
| `SettlementRecorder` | Do **not** invent until bridge exists |
| `DeadLetterRepository` | Not present; Kafka DLQ via publisher — documented |
