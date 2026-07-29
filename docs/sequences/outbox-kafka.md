# Transactional Outbox & Kafka

## Pattern

Ledger posts write domain events to `outbox_messages` in the **same PostgreSQL
transaction** as the ledger row, wallet balance update, idempotency key, and audit log.
A dedicated **outbox publisher** worker polls unpublished rows and publishes them to
Kafka/Redpanda (`stip.transactions`). Consumers process events with retries; exhausted
failures go to `stip.transactions.dlq`.

```mermaid
sequenceDiagram
    participant API as Ledger Use Case
    participant DB as PostgreSQL
    participant OB as Outbox Publisher
    participant K as Kafka/Redpanda
    participant N as Notification CG
    participant A as Analytics CG
    participant R as Reconciliation CG
    participant DLQ as stip.transactions.dlq

    API->>DB: BEGIN<br/>ledger + wallet + idempotency + audit + outbox
    API->>DB: COMMIT
    OB->>DB: SELECT outbox FOR UPDATE SKIP LOCKED
    OB->>K: publish stip.transactions
    OB->>DB: mark published
    K-->>N: fan-out (group stip-notifications)
    K-->>A: fan-out (group stip-analytics)
    K-->>R: fan-out (group stip-reconciliation)
    alt handler fails after retries
        N->>DLQ: publish failure envelope
    end
```

## Events

| Event | When |
|-------|------|
| `transaction.created` | Credit, debit, or reversal posted |
| `transaction.completed` | Same post reaches terminal success (sync completion) |
| `refund.completed` | Refund posted |

Wire envelopes include `schema_version` (see ADR 0007). Transport topics live in
`application/messaging/constants.py`, not in the domain model.

## Consumers

| Service | Group id | Handles |
|---------|----------|---------|
| Notification | `stip-notifications` | created, completed, refund.completed |
| Analytics | `stip-analytics` | completed, refund.completed |
| Reconciliation | `stip-reconciliation` | completed, refund.completed |

Separate consumer groups provide **competing-consumer fan-out** so each service sees every event.

## Retry & DLQ

- **Publisher**: retries temporary broker errors via exponential backoff; after
  `STIP_OUTBOX_MAX_PUBLISH_ATTEMPTS`, publishes to DLQ and marks the outbox row published
  to avoid infinite loops.
- **Consumers**: `ReliableEventDispatcher` retries handler failures; on exhaustion publishes
  a DLQ envelope `{consumer_group, attempts, error, original_event}`.

## Run locally

```bash
docker compose up -d postgres redpanda
uv run alembic upgrade head
uv run uvicorn stip.main:app --reload
uv run python -m stip.workers.outbox_publisher
uv run python -m stip.workers.event_consumers
```

Kafka advertised externally on `localhost:19092` (see Compose).
