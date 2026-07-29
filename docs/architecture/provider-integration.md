# Provider Integration & Enterprise Integration Patterns

STIP integrates three **fictional** payment providers through a shared port. This document
explains which enterprise integration patterns (EIP / Hohpe & Woolf, plus hexagonal
architecture) are used and where they appear in code.

## Providers

| Provider | Adapter | Native quirks (intentionally different) |
|----------|---------|-------------------------------------------|
| NexusPay | `infrastructure/providers/nexuspay.py` | `/v1/charges`, amount in minor units, `X-Nexus-Signature` |
| OrbitClear | `infrastructure/providers/orbitclear.py` | `/payments`, amount as major-unit decimal string, `Orbit-Signature: sha256=…` |
| LedgerLink | `infrastructure/providers/ledgerlink.py` | `/api/transfer` envelope, cents as strings, signature over `timestamp.body` |

## Pattern map

```mermaid
flowchart LR
    API[Presentation API] --> UC[Application Use Cases]
    UC --> Port[PaymentProvider Port]
    Port --> GW[RetryingPaymentProvider Gateway]
    GW --> A1[NexusPay Adapter]
    GW --> A2[OrbitClear Adapter]
    GW --> A3[LedgerLink Adapter]
    UC --> IR[Idempotent Receiver]
    IR --> CB[(provider_callbacks)]
    A1 --> HTTP[HTTP + Timeouts]
    A2 --> HTTP
    A3 --> HTTP
```

### 1. Ports and Adapters (Hexagonal Architecture)

- **Port**: `application/providers/ports.py` → `PaymentProvider`
- **Adapters**: NexusPay / OrbitClear / LedgerLink implement the same operations with
  provider-specific HTTP shapes and auth headers
- Domain/application code never imports provider SDKs or URL paths

### 2. Message Translator / Canonical Data Model

Outbound and inbound payloads are normalized to:

- `ProviderPaymentRequest` / `ProviderPaymentResult`
- `ProviderCallbackEvent`

Each adapter translates proprietary JSON ↔ canonical model (e.g. OrbitClear major units ↔
integer minor units).

### 3. Messaging Gateway

`RetryingPaymentProvider` wraps any adapter and is the single outbound gateway for:

- retries
- attempt logging
- policy enforcement

Callbacks are not retried at the gateway (verification/parse are local CPU work).

### 4. Retry with exponential backoff + jitter

`application/common/retry.py` (re-exported from `application/providers/retry.py`):

- Retries exceptions matching `retry_on` (default: **`TemporaryError`**, which includes
  `TemporaryProviderError` and `TemporaryPublishError`)
- Permanent provider failures (`PermanentProviderError`) are not temporary and are not retried
- Configurable via `STIP_PROVIDER_MAX_ATTEMPTS` and backoff settings
- Consumers reuse the same policy with `retry_on=Exception`, then publish DLQ envelopes

### 5. Timeout

Each `httpx.AsyncClient` is constructed with `httpx.Timeout(STIP_PROVIDER_TIMEOUT_SECONDS)`.
Timeouts surface as `TemporaryProviderError` and are retryable.

### 6. Idempotent Receiver (duplicate callbacks)

`ProcessProviderCallback`:

1. Verify signature
2. Parse to canonical event
3. Lookup `(provider, event_id)` in `provider_callbacks`
4. If present → return `duplicate=true` (HTTP 200) without side effects
5. Else → persist and return `duplicate=false`

Unique DB constraint `uq_provider_callbacks_provider_event` enforces uniqueness under concurrency.

### 7. Correlation / Reference identifiers

Outbound requests carry:

- `idempotency_key` (provider-native header per adapter)
- `reference` (merchant / internal correlation)

Callbacks preserve `event_id` and `external_payment_id` for later ledger/webhook milestones.

### 8. Failure classification (temporary vs permanent)

| Class | Examples | Behavior |
|-------|----------|----------|
| Temporary | timeout, connection reset, 429, 503 | Retry then fail as 503 to API callers |
| Permanent | 400, 401, 404, unknown status enums | Fail fast as 422; no retry |

This mirrors the EIP guidance to avoid retrying non-idempotent or deterministic client errors
blindly (outbound calls are still protected by provider idempotency keys).

## Sequence — outbound create with retries

```mermaid
sequenceDiagram
    participant API
    participant UC as CreateProviderPayment
    participant GW as RetryingPaymentProvider
    participant AD as Provider Adapter
    participant P as External Provider

    API->>UC: create payment
    UC->>GW: create_payment(canonical request)
    GW->>AD: attempt 1
    AD->>P: HTTP (timeout budget)
    P-->>AD: 503
    AD-->>GW: TemporaryProviderError
    GW->>GW: backoff + jitter
    GW->>AD: attempt 2
    AD->>P: HTTP
    P-->>AD: 200 provider JSON
    AD->>AD: Message Translator → canonical result
    AD-->>GW: ProviderPaymentResult
    GW-->>UC: result
    UC-->>API: 201
```

## Sequence — duplicate callback

```mermaid
sequenceDiagram
    participant Provider
    participant API as POST /providers/{name}/callbacks
    participant UC as ProcessProviderCallback
    participant DB as provider_callbacks

    Provider->>API: callback event_id=E1
    API->>UC: verify + parse
    UC->>DB: lookup E1
    DB-->>UC: miss
    UC->>DB: insert E1
    UC-->>API: duplicate=false

    Provider->>API: redelivery event_id=E1
    API->>UC: verify + parse
    UC->>DB: lookup E1
    DB-->>UC: hit
    UC-->>API: duplicate=true (no reprocess)
```

## Why this design

- **Swap providers** without rewriting ledger/wallet code (OCP)
- **Survive blips** via timeout + classified retries
- **Survive webhook at-least-once delivery** via idempotent receiver
- **Keep demos honest** with three deliberately incompatible fictional APIs
