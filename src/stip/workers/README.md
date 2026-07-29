# Workers

Long-running processes distinct from the API:

- Transactional outbox publisher
- Webhook processor and retry/DLQ handling
- Reconciliation jobs

Workers share domain and application code; they wire a different composition root.
