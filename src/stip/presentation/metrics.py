"""Prometheus metrics endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

router = APIRouter(tags=["Metrics"])

REQUESTS = Counter(
    "stip_http_requests_total",
    "HTTP requests",
    ["method", "path", "status"],
)
TX_TOTAL = Counter(
    "stip_transactions_total",
    "Ledger transaction outcomes",
    ["operation", "result"],
)
IDEMPOTENCY = Counter(
    "stip_idempotency_total",
    "Idempotency outcomes",
    ["result"],
)
CALLBACKS = Counter(
    "stip_provider_callbacks_total",
    "Provider callback outcomes",
    ["provider", "result"],
)
REQUEST_LATENCY = Histogram(
    "stip_http_request_latency_seconds",
    "HTTP request latency",
    ["method", "path"],
)
RATE_LIMIT_ALLOWED = Counter(
    "stip_rate_limit_allowed_total",
    "Requests allowed by rate limiter",
)
RATE_LIMIT_REJECTED = Counter(
    "stip_rate_limit_rejected_total",
    "Requests rejected by rate limiter",
    ["decision"],
)
RATE_LIMIT_REDIS_ERRORS = Counter(
    "stip_rate_limit_redis_errors_total",
    "Redis errors during rate limiting",
)
RATE_LIMIT_POLICY_EVENTS = Counter(
    "stip_rate_limit_policy_events_total",
    "Fail-open / fail-closed rate-limit policy events",
    ["policy"],
)
DEPENDENCY_STATUS = Counter(
    "stip_dependency_checks_total",
    "Dependency readiness check outcomes",
    ["dependency", "status"],
)
DEPENDENCY_LATENCY = Histogram(
    "stip_dependency_check_latency_seconds",
    "Dependency readiness check latency",
    ["dependency"],
)
OUTBOX_AMBIGUOUS_RECOVERY = Counter(
    "stip_outbox_ambiguous_publish_recovery_total",
    "Outbox rows republished after ack-before-mark crash recovery",
)
CONSUMER_IDEMPOTENCY_HIT = Counter(
    "stip_consumer_idempotency_hit_total",
    "Consumer skipped work due to durable idempotency record",
    ["consumer"],
)
CONSUMER_DUPLICATE_DELIVERY = Counter(
    "stip_consumer_duplicate_delivery_total",
    "Duplicate event deliveries observed by consumers",
    ["consumer"],
)
OUTBOX_RECOVERED_MESSAGE = Counter(
    "stip_outbox_recovered_message_total",
    "Outbox messages recovered after ambiguous publish",
)


@router.get(
    "/metrics",
    summary="Prometheus metrics",
    include_in_schema=True,
)
async def metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
