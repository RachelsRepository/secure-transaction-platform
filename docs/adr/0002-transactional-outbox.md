# ADR 0002: Transactional Outbox for Domain Events

- **Status:** Accepted
- **Date:** 2026-07-28

## Context

Ledger posts must emit events (`transaction.created`, `transaction.completed`,
`refund.completed`) without dual-write inconsistency between PostgreSQL and Kafka.

## Decision

Use the **transactional outbox** pattern:

1. Within the same DB transaction as the ledger entry / wallet / idempotency / audit,
   insert rows into `outbox_messages`
2. A dedicated worker polls unpublished rows (`FOR UPDATE SKIP LOCKED`), publishes to
   `stip.transactions`, and marks rows published
3. Consumer groups (notification, analytics, reconciliation) process with retries;
   exhaustion publishes to `stip.transactions.dlq`

## Consequences

- At-least-once delivery; consumers must be idempotent when real side effects land
- Slight publish lag bounded by poll interval
- No distributed transaction coordinator required
