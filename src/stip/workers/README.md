# Workers

Background processes with their own composition roots:

| Module | Role |
|--------|------|
| `outbox_publisher` | Poll `outbox_messages` → publish `stip.transactions` |
| `event_consumers` | Fan-out consumer groups: notifications, analytics, reconciliation |

See [`docs/sequences/outbox-kafka.md`](../../../docs/sequences/outbox-kafka.md) and
[ADR 0002](../../../docs/adr/0002-transactional-outbox.md).
