# Transaction Processing Flows

Sequence and state diagrams for STIP ledger posting.

## Credit / Debit happy path

```mermaid
sequenceDiagram
    autonumber
    participant Client
    participant API as FastAPI (Presentation)
    participant UC as Ledger Use Case
    participant Idem as Idempotency Store
    participant Wallet as Wallet Row (FOR UPDATE)
    participant Ledger as Ledger Entries
    participant Audit as Audit Logs
    participant DB as PostgreSQL TX

    Client->>API: POST /v1/transactions/credits<br/>Idempotency-Key + body
    API->>UC: CreditWallet.execute(command)
    UC->>Idem: lookup(actor_id, key)
    alt key exists with same hash
        Idem-->>UC: stored response
        UC-->>API: TransactionResult (idempotent_replay=true)
        API-->>Client: 201 replay
    else key missing
        UC->>Wallet: SELECT ... FOR UPDATE
        UC->>UC: LedgerPoster.credit/debit
        UC->>Ledger: INSERT entry
        UC->>Wallet: UPDATE balances
        UC->>Idem: INSERT key + response snapshot
        UC->>Audit: INSERT before/after
        UC->>DB: INSERT outbox_messages (domain events)
        UC->>DB: COMMIT (single atomic transaction)
        UC-->>API: TransactionResult
        API-->>Client: 201 created
    end
```

## Refund flow

```mermaid
sequenceDiagram
    autonumber
    participant Client
    participant UC as RefundTransaction
    participant Ledger as Ledger Repository
    participant Poster as LedgerPoster
    participant Wallet as Wallet (locked)

    Client->>UC: refund(amount, related_debit_id)
    UC->>Wallet: lock wallet
    UC->>Ledger: load original debit
    UC->>Ledger: sum existing refunds
    UC->>Poster: refund(original, amount, already_refunded)
    alt amount > remaining
        Poster-->>UC: ConflictError
    else ok
        Poster-->>UC: +available, REFUND entry
        UC->>Ledger: insert refund entry
        UC->>Wallet: save balances
        UC->>UC: write idempotency + audit
    end
```

## Reversal flow

```mermaid
sequenceDiagram
    autonumber
    participant Client
    participant UC as ReverseTransaction
    participant Poster as LedgerPoster

    Client->>UC: reverse(original_id, amount=original.amount)
    UC->>UC: reject if amount mismatch
    UC->>UC: reject if refunds exist on debit
    UC->>UC: reject if reversal already exists
    UC->>Poster: reverse(original)
    alt original is CREDIT
        Poster->>Poster: decrease available
    else original is DEBIT
        Poster->>Poster: increase available
    end
    Poster->>Poster: mark original status=reversed
    UC->>UC: persist entry + original + wallet + audit
```

## Concurrency model

```mermaid
flowchart TD
    A[Request A] --> L[Row lock wallet via SELECT FOR UPDATE]
    B[Request B] --> Q[Waits on same wallet row]
    L --> M[Mutate balances + insert ledger]
    M --> C[COMMIT releases lock]
    C --> Q
    Q --> M2[Request B sees updated balance]
    M2 --> C2[COMMIT]
```

## Entry type effects

```mermaid
flowchart LR
    subgraph increase [Increase available]
        CR[CREDIT]
        RF[REFUND]
        RD[REVERSAL of DEBIT]
    end
    subgraph decrease [Decrease available]
        DB[DEBIT]
        RC[REVERSAL of CREDIT]
    end
    W[(Wallet available_balance_minor)]
    CR --> W
    RF --> W
    RD --> W
    DB --> W
    RC --> W
```

## Error map

| Condition | Domain error | HTTP |
|-----------|--------------|------|
| Wallet / tx missing | `NotFoundError` | 404 |
| Insufficient funds | `InsufficientFundsError` | 409 |
| Illegal state / idempotency reuse with different body | `ConflictError` | 409 |
| Invalid amount / currency / payload | `ValidationError` | 422 |
