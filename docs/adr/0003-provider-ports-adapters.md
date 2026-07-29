# ADR 0003: Provider Ports and Adapters

- **Status:** Accepted
- **Date:** 2026-07-28

## Context

STIP integrates three fictional providers (NexusPay, OrbitClear, LedgerLink) with
intentionally incompatible HTTP shapes, amount encodings, and webhook signatures.

## Decision

- Define a single `PaymentProvider` port in the application layer
- Implement one adapter per provider (Message Translator)
- Wrap adapters with `RetryingPaymentProvider` (Messaging Gateway)
- Normalize payloads to canonical domain models (`ProviderPaymentRequest`,
  `ProviderCallbackEvent`, …)
- Persist callbacks via an Idempotent Receiver keyed by `(provider, event_id)`

Keep adapters separate rather than one config-driven mega-adapter — the portfolio
value is showing incompatible enterprise integrations.

## Consequences

- Application use cases stay provider-agnostic
- Shared HTTP helpers (`header_get`, `parse_json_bytes`, …) reduce duplication without
  collapsing provider identity
- Callbacks currently store events only; bridging into ledger credits is a future milestone
