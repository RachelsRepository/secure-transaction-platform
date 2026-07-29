# Domain Layer

Pure business logic: entities, value objects, aggregates, domain services, and domain errors.

## Rules

- No imports from FastAPI, SQLAlchemy, Redis, Kafka, or other frameworks
- Express invariants in the domain, not in HTTP handlers
- Prefer immutable value objects for money, identifiers, and credentials metadata
- Money is integer **minor units** ([ADR 0004](../../../docs/adr/0004-money-as-integer-minor-units.md))

## Current models

| Area | Types |
|------|-------|
| Wallets | `Wallet`, `WalletStatus`, currency/balance value objects |
| Ledger | `LedgerEntry`, `LedgerPoster`, entry types/statuses |
| Audit | `AuditLog`, `AuditAction`, `AuditResourceType` |
| Providers | Canonical payment/callback models + provider errors |
| Events | `DomainEvent`, `DomainEventType`, `events_for_ledger_entry` |
| Shared | `DomainError` hierarchy (`TemporaryError`, …) |

`pending_balance_minor` is reserved for future hold/capture flows and is not mutated by posting today.
