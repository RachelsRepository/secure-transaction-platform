# Architecture Overview

```mermaid
flowchart TB
  subgraph presentation [Presentation]
    API[FastAPI routers]
  end

  subgraph application [Application]
    UC[Use cases]
    Ports[Ports / Protocols]
    Retry[common.RetryPolicy]
  end

  subgraph domain [Domain]
    Wallet[Wallet]
    Ledger[LedgerPoster / LedgerEntry]
    Events[DomainEvent]
    Providers[Provider canonical models]
  end

  subgraph infrastructure [Infrastructure]
    PG[(PostgreSQL)]
    Kafka[[Redpanda / Kafka]]
    HTTP[Provider HTTP adapters]
    Deps[dependencies.py composition]
  end

  subgraph workers [Workers]
    Outbox[outbox_publisher]
    Consumers[event_consumers]
  end

  API --> UC
  UC --> Ports
  UC --> domain
  Ports -.-> Deps
  Deps --> PG
  Deps --> HTTP
  Outbox --> PG
  Outbox --> Kafka
  Consumers --> Kafka
  Retry --> UC
```

## Bounded contexts (logical)

| Context | Owns | Persistence |
|---------|------|-------------|
| Wallets | balances, status | `wallets` |
| Ledger | append-only entries, posting rules | `ledger_entries`, `idempotency_keys`, `audit_logs` |
| Providers | outbound payments, inbound callbacks | `provider_callbacks` |
| Messaging | outbox relay, consumer projections | `outbox_messages`, Kafka topics |

## Key flows

- Ledger posting: [`../sequences/transactions.md`](../sequences/transactions.md)
- Outbox / Kafka: [`../sequences/outbox-kafka.md`](../sequences/outbox-kafka.md)
- Provider EIP map: [`provider-integration.md`](provider-integration.md)
- Diagrams: [`diagrams.md`](diagrams.md)
- Walkthrough: [`end-to-end-walkthrough.md`](end-to-end-walkthrough.md)
- Decisions: [`../adr/`](../adr/)
