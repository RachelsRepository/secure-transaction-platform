# ADR 0006: Flush-Only Repositories and Request-Scoped Unit of Work

- **Status:** Accepted
- **Date:** 2026-07-28

## Context

Ledger posts touch wallet + ledger + idempotency + audit + outbox atomically.
Use cases should not call `commit()` themselves (hard to compose and test).

## Decision

- SQLAlchemy repositories **flush** changes but do not commit
- FastAPI `get_session` commits on success and rolls back on error (implicit UoW)
- Workers open a session per outbox batch and commit after publish marking

A formal `LedgerUnitOfWork` protocol remains an optional future refinement for DI
ergonomics; the current pattern is explicit and easy to reason about.

## Consequences

- One HTTP request = one DB transaction for mutating endpoints
- Integration tests can assert atomicity by forcing mid-flight failures
- Presentation must obtain sessions via the shared dependency
