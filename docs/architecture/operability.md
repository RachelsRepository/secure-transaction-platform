"""Rate limiting, readiness, fictional provider, and chaos/recovery notes."""

# Rate limiting (Redis-distributed)

STIP uses a Redis fixed-window limiter (`INCR` + `EXPIRE` via Lua) shared across
API replicas. Keys expire after the window so Redis cannot accumulate unbounded
rate-limit state.

Buckets:

- `default` — `STIP_RATE_LIMIT_REQUESTS_PER_MINUTE`
- `mutation` — stricter `STIP_RATE_LIMIT_MUTATION_PER_MINUTE` for POST/PUT/PATCH/DELETE
- `auth` — `STIP_RATE_LIMIT_AUTH_PER_MINUTE` for `/v1/auth/token`
- `callback` — `STIP_RATE_LIMIT_CALLBACK_PER_MINUTE` for provider callbacks

Identity: bearer token prefix + client IP when authenticated; IP otherwise.

## Fail-open / fail-closed

When Redis is unavailable:

- `STIP_RATE_LIMIT_FAIL_CLOSED=true` (default): mutations/auth/callbacks return **503**
  and emit `stip_rate_limit_policy_events_total{policy="fail_closed"}`.
- `STIP_RATE_LIMIT_FAIL_CLOSED=false`: requests are allowed and counted as fail-open.

Readiness also requires Redis, so a Redis outage marks the instance not-ready.

# Readiness

- `/health/live` — process only
- `/health/ready` — PostgreSQL, Redis, and Kafka/Redpanda TCP with short timeouts
  and structured per-component status

# Fictional provider

Compose service `fictional-provider` implements NexusPay-shaped HTTP:

- `POST /v1/charges`, `GET /v1/charges/{id}`, refunds/cancel
- HMAC `X-Nexus-Signature` callbacks to the API
- Deterministic scenarios via `metadata.scenario` or `reference` keywords

# Chaos / recovery

`tests/chaos` (marker `chaos`) exercises:

- Redis outage (readiness + fail-closed mutations / fail-open reads)
- PostgreSQL outage readiness with liveness preserved
- Kafka/Redpanda outage with financial commit + recovery
- Outbox worker restart with pending work
- API restart + idempotent replay
- Full stack restart persistence
- Provider timeout with no partial balances

# Reconciliation

`POST /v1/admin/reconcile` (admin scope) and the reconciliation worker classify open
payment intents against provider status and **apply corrections** when the provider
shows succeeded/failed but the callback was missing (captures/releases holds).

# Coverage

Unit gate: ≥80% on domain/application/HTTP (ORM persistence models omitted from the
unit gate; covered by `tests/integration`). Runtime CI job runs Compose e2e + chaos
+ a second clean volume cycle.
