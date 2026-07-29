# Diagrams (Release 0.2.0)

## System context

```mermaid
C4Context
    title STIP system context
    Person(dev, "API consumer", "Portfolio / local client")
    System(stip, "STIP API + workers", "Wallets, ledger, provider sims, outbox")
    System_Ext(pg, "PostgreSQL", "Source of truth + outbox")
    System_Ext(kafka, "Redpanda", "stip.transactions + DLQ")
    System_Ext(prov, "Fictional providers", "NexusPay / OrbitClear / LedgerLink HTTP")
    Rel(dev, stip, "HTTPS JSON /v1")
    Rel(stip, pg, "SQL")
    Rel(stip, kafka, "Produce/consume")
    Rel(stip, prov, "HTTP + webhooks")
```

If C4 rendering is unavailable, equivalent flowchart:

```mermaid
flowchart LR
  Client([API client]) --> API[STIP FastAPI]
  API --> PG[(PostgreSQL)]
  API --> Prov[Fictional provider HTTP]
  Workers[Outbox + consumers] --> PG
  Workers --> RP[[Redpanda]]
  Prov -.->|callbacks| API
```

## Container architecture

```mermaid
flowchart TB
  subgraph api [API process]
    FastAPI[presentation routers]
    UC[application use cases]
    FastAPI --> UC
  end
  subgraph workers [Worker processes]
    OB[outbox_publisher]
    EC[event_consumers]
  end
  PG[(PostgreSQL)]
  RP[[Redpanda]]
  HTTP[Provider adapters]
  UC --> PG
  UC --> HTTP
  OB --> PG
  OB --> RP
  EC --> RP
```

## Dependency direction

```mermaid
flowchart TB
  P[presentation] --> A[application]
  A --> D[domain]
  I[infrastructure adapters] --> A
  I --> D
  W[workers] --> A
  W --> I
```

Domain and application do not import infrastructure.

## Provider integration (EIP)

```mermaid
flowchart LR
  API --> UC[CreateProviderPayment / ProcessProviderCallback]
  UC --> RES[ProviderResolver]
  RES --> GW[RetryingPaymentProvider]
  GW --> NX[NexusPayAdapter]
  GW --> OC[OrbitClearAdapter]
  GW --> LL[LedgerLinkAdapter]
  UC --> CB[(provider_callbacks)]
```

Patterns: Ports/Adapters, Message Translator, Retry + Time Limiter, Idempotent Receiver,
Content-Based Router (`ProviderResolver`).

## Synchronous provider flow

```mermaid
sequenceDiagram
  participant C as Client
  participant API as Providers API
  participant R as ProviderResolver
  participant G as RetryingPaymentProvider
  participant A as Adapter
  C->>API: POST /providers/{name}/payments
  API->>R: get(name)
  R->>G: create_payment(canonical)
  G->>A: HTTP with timeout
  alt temporary failure
    A-->>G: TemporaryProviderError
    G->>A: retry with backoff
  else permanent failure
    A-->>G: PermanentProviderError
    G-->>API: no retry
  end
  G-->>API: ProviderPaymentResult
```

## Asynchronous provider callback flow

```mermaid
sequenceDiagram
  participant P as Provider
  participant API as Callback endpoint
  participant UC as ProcessProviderCallback
  participant DB as provider_callbacks
  P->>API: POST callback + signature
  API->>UC: verify + parse
  UC->>DB: lookup provider+event_id
  alt duplicate
    DB-->>UC: existing
    UC-->>API: duplicate=true
  else new
    UC->>DB: insert unique row
    UC-->>API: duplicate=false
  end
  Note over UC: Does not settle wallets in 0.2.0
```

## Transactional outbox flow

```mermaid
sequenceDiagram
  participant UC as Ledger use case
  participant DB as PostgreSQL
  participant OB as PublishOutboxBatch
  participant K as Redpanda
  UC->>DB: BEGIN ledger+outbox
  UC->>DB: COMMIT
  OB->>DB: SELECT unpublished
  OB->>K: publish
  OB->>DB: mark published
```

## Kafka consumer and DLQ flow

```mermaid
flowchart TB
  T[stip.transactions] --> N[stip-notifications]
  T --> A[stip-analytics]
  T --> R[stip-reconciliation]
  N -->|retries exhausted| DLQ[stip.transactions.dlq]
  A -->|retries exhausted| DLQ
  R -->|retries exhausted| DLQ
  OB[outbox max attempts] --> DLQ
```

## Ledger entry state transitions

```mermaid
stateDiagram-v2
  [*] --> Posted: credit/debit/refund
  Posted --> Reversed: reversal of credit/debit
  note right of Posted: Append-only entries; refunds create new rows
```

Wallet status (separate aggregate):

```mermaid
stateDiagram-v2
  [*] --> active
  active --> frozen
  frozen --> active
  active --> closed: zero balances
  frozen --> closed: zero balances
```
