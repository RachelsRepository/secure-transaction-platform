# ADR 0007: Event Schema Versioning (Deferred)

- **Status:** Accepted (minimal) / further dual-read strategy Deferred
- **Date:** 2026-07-28

## Context

Outbox and Kafka envelopes need a stable contract for consumers. Full dual-read
compatibility matrices are premature for this portfolio milestone.

## Decision

- Include `schema_version: 1` on every `DomainEvent.to_message()` envelope
- `from_message` defaults missing versions to `1` for older test fixtures
- Do **not** introduce Avro/Protobuf registries or multi-version dispatch yet

## Consequences

- Consumers can reject or branch on unknown versions later
- Breaking payload changes should bump `EVENT_SCHEMA_VERSION` and ship an ADR
- Compatibility dual-read remains a future milestone
