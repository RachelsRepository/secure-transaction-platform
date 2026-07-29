# Database — Ledger

## Entity relationship (logical)

```mermaid
erDiagram
    WALLETS ||--o{ LEDGER_ENTRIES : has
    LEDGER_ENTRIES ||--o{ LEDGER_ENTRIES : related_to
    ACTORS ||--o{ IDEMPOTENCY_KEYS : owns
    ACTORS ||--o{ AUDIT_LOGS : performs
    WALLETS ||--o{ AUDIT_LOGS : concerns
    LEDGER_ENTRIES ||--o{ OUTBOX_MESSAGES : emits

    WALLETS {
        uuid id PK
        uuid owner_id
        string currency
        bigint available_balance_minor
        bigint pending_balance_minor
        string status
        timestamptz created_at
        timestamptz updated_at
    }

    LEDGER_ENTRIES {
        uuid id PK
        uuid wallet_id FK
        string entry_type
        string status
        bigint amount_minor
        string currency
        uuid actor_id
        uuid correlation_id
        uuid related_entry_id FK
        text description
        timestamptz created_at
    }

    IDEMPOTENCY_KEYS {
        uuid id PK
        uuid actor_id
        string idempotency_key
        string request_hash
        uuid transaction_id
        jsonb response_payload
        timestamptz created_at
    }

    AUDIT_LOGS {
        uuid id PK
        uuid actor_id
        string action
        string resource_type
        uuid resource_id
        uuid wallet_id
        uuid correlation_id
        jsonb before_state
        jsonb after_state
        timestamptz created_at
    }

    OUTBOX_MESSAGES {
        uuid id PK
        string event_type
        uuid aggregate_id
        jsonb payload
        timestamptz created_at
        timestamptz published_at
        int publish_attempts
        text last_error
    }
```

## Atomic posting unit of work

Within one PostgreSQL transaction:

1. Resolve idempotency key (read)
2. `SELECT wallet FOR UPDATE`
3. Insert `ledger_entries` row
4. Update wallet balances (and original entry status on reversal)
5. Insert `idempotency_keys` snapshot
6. Insert `audit_logs` before/after
7. Insert `outbox_messages` for domain events
8. `COMMIT`
