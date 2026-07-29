# Domain Layer

Pure business logic: entities, value objects, aggregates, domain services, and domain errors.

## Rules

- No imports from FastAPI, SQLAlchemy, Redis, Kafka, or other frameworks
- Express invariants in the domain, not in HTTP handlers
- Prefer immutable value objects for money, identifiers, and credentials metadata
