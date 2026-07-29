# ADR 0001: Clean Architecture Layering

- **Status:** Accepted
- **Date:** 2026-07-28

## Context

STIP is a portfolio backend meant to demonstrate senior engineering practices.
Framework and infrastructure choices (FastAPI, SQLAlchemy, Kafka) must not leak
into business rules so the domain remains testable and portable.

## Decision

Organize code as:

```text
Presentation  →  Application (use cases + ports)  →  Domain
                       ↑
                 Infrastructure (adapters)
```

- **Domain**: entities, value objects, domain services, errors — no framework imports
- **Application**: use cases, DTOs, Protocol ports
- **Infrastructure**: Postgres, Kafka, HTTP providers, config, composition helpers
- **Presentation**: FastAPI routers mapping HTTP ↔ use cases
- **Workers**: separate composition roots for outbox publisher and consumers

Dependency rule: source code dependencies point **inward** toward the domain.

## Consequences

- Unit tests can exercise ledger/wallet rules with in-memory fakes
- Swapping Kafka for another broker only touches infrastructure + workers
- Presentation must not construct SQLAlchemy repositories directly; wire via
  `infrastructure/dependencies.py`
