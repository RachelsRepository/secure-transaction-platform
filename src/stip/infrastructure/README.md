# Infrastructure Layer

Adapters that implement application ports: PostgreSQL repositories, Kafka publisher/consumer,
HTTP provider clients, settings, logging, and FastAPI dependency factories.

## Notes

- Repositories are **flush-only**; request/worker sessions own commit/rollback
- Redis is configured and Compose-provisioned; application usage (rate limits/sessions)
  is planned with the auth milestone
- JWT / password hashing are **not** implemented yet (auth roadmap)
- Composition helpers live in `dependencies.py` so presentation routers stay thin
