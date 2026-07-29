# Suggested Future Abstractions

Portfolio-sized next steps that improve cohesion without over-engineering.

## 1. `LedgerUnitOfWork` protocol

Today ledger use cases take five repository ports. A thin UoW protocol:

```python
class LedgerUnitOfWork(Protocol):
    wallets: WalletRepository
    ledger: LedgerRepository
    idempotency: IdempotencyRepository
    audits: AuditRepository
    outbox: OutboxRepository
```

…would shrink DI factories while preserving flush-only + session commit semantics
([ADR 0006](../adr/0006-flush-only-repositories.md)).

## 2. Provider callback → ledger bridge

`ProcessProviderCallback` stores rows only. A command handler that credits/debits
wallets using `external_payment_id` as the idempotency key would close the
provider ↔ ledger product loop.

## 3. Stronger projection ports

Handlers already depend on `EventProjection`. Next adapters:

- metrics exporter for analytics
- durable reconciliation work queue
- notification channel (email/SMS stub)

Keep `LoggingEventProjection` as the default local sink.

## 4. Hold / capture via `pending_balance_minor`

The field exists on wallets but is unused by `LedgerPoster`. Auth-hold / capture
posting rules would make pending balances meaningful.

## 5. Explicit outbound webhook dispatcher

Separate from Kafka consumers: durable outbound webhooks with their own outbox
table, retries, and DLQ (roadmap item).
