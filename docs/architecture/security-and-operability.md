# Security and Operability Status (0.2.0)

Honest inventory for portfolio reviewers. Do not treat “production-style” as
“production-complete.”

## Legend

- **Implemented** — present and exercised by code/tests
- **Partially implemented** — scaffolding or subset only
- **Planned** — roadmap / ADR deferral

| Area | Status | Notes |
|------|--------|-------|
| Callback HMAC verification | Implemented | Per-adapter verify; secrets from settings / env |
| Secrets management | Partially implemented | Env vars + `.env.example`; no vault/KMS |
| Authentication / authorization | Planned | Owner UUID only; JWT/RBAC milestone |
| Rate limiting | Planned | Redis provisioned, unused by app |
| PII / payment-data handling | Partially implemented | Synthetic domain; no retention policy/tokenization |
| Structured logging | Implemented | `structlog` configuration |
| Distributed tracing | Planned | No OpenTelemetry wiring |
| Metrics | Planned | Logs only for consumer projections |
| Health checks | Implemented | `/health`, `/ready` (DB ping) |
| Migration safety | Partially implemented | Ordered Alembic revisions; no expand/contract playbook |
| DLQ replay tooling | Planned | DLQ topic exists; no replay CLI |
| Operational runbooks | Planned | Docs under `docs/`; no on-call runbook set |
| Circuit breakers | Planned | Retries + timeouts only |
| Idempotent callbacks | Implemented | App check + DB unique `(provider, event_id)` |
| Transactional outbox | Implemented | Same TX as ledger post |
| At-least-once messaging | Implemented | Outbox + consumer retries + DLQ |
| Exactly-once delivery | Not claimed | Consumers must be idempotent when side effects grow |

## Security notes for demos

- Use Compose secrets only for local simulation
- Do not commit `.env` (gitignored)
- Webhook secrets in settings are for fictional providers
