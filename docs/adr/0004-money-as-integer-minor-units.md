# ADR 0004: Money as Integer Minor Units

- **Status:** Accepted
- **Date:** 2026-07-28

## Context

Floating-point money causes rounding bugs. Providers disagree on major vs minor units
(OrbitClear uses decimal major strings; NexusPay/LedgerLink use integers).

## Decision

- Persist and compute all wallet/ledger amounts as non-negative **integers in minor units**
- Currency is an ISO 4217 code validated at the domain boundary
- Provider adapters translate proprietary encodings ↔ minor units at the edge

## Consequences

- Domain math is exact integer arithmetic
- API consumers must send/receive minor units (documented in OpenAPI)
- Display formatting is a presentation concern, not a domain one
