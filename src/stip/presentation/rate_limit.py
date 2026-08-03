"""HTTP rate limiting middleware — Redis-distributed fixed windows."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from stip.infrastructure.config import Settings
from stip.infrastructure.rate_limit import RateLimiter

logger = logging.getLogger(__name__)

_MUTATION_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Enforce per-identity fixed-window limits via ``app.state.rate_limiter``."""

    def __init__(self, app: ASGIApp, *, settings: Settings) -> None:
        super().__init__(app)
        self._settings = settings

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if not self._settings.rate_limit_enabled:
            return await call_next(request)

        path = request.url.path
        if path in {"/health", "/health/live", "/health/ready", "/ready", "/metrics"}:
            return await call_next(request)

        limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
        if limiter is None:
            if request.method in _MUTATION_METHODS or _is_auth_or_callback(path):
                logger.warning("rate_limit_unavailable path=%s method=%s", path, request.method)
                return JSONResponse(
                    status_code=503,
                    content={"detail": "rate limiter unavailable"},
                )
            return await call_next(request)

        identity = _client_identity(request)
        limit, bucket = _limit_for(request, self._settings)
        high_risk = request.method in _MUTATION_METHODS or _is_auth_or_callback(path)
        # Mutations/auth/callbacks fail closed; GETs fail open when Redis is down.
        result = await limiter.check(
            f"{bucket}:{identity}",
            limit=limit,
            window_seconds=60,
            fail_closed=high_risk if self._settings.rate_limit_fail_closed else False,
        )
        if not result.allowed:
            status = 503 if result.decision.value.startswith("fail_") else 429
            return JSONResponse(
                status_code=status,
                content={
                    "detail": (
                        "rate limit exceeded" if status == 429 else "rate limiter unavailable"
                    )
                },
                headers={"Retry-After": "60"} if status == 429 else {},
            )
        return await call_next(request)


def _is_auth_or_callback(path: str) -> bool:
    return path.rstrip("/").endswith("/auth/token") or (
        "/providers/" in path and path.rstrip("/").endswith("/callbacks")
    )


def _client_identity(request: Request) -> str:
    auth = request.headers.get("authorization")
    if auth and auth.lower().startswith("bearer "):
        token = auth.split(" ", 1)[1].strip()
        return f"tok:{token[:24]}:{_client_ip(request)}"
    return f"ip:{_client_ip(request)}"


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client:
        return request.client.host
    return "unknown"


def _limit_for(request: Request, settings: Settings) -> tuple[int, str]:
    path = request.url.path
    if path.rstrip("/").endswith("/auth/token"):
        return settings.rate_limit_auth_per_minute, "auth"
    if "/providers/" in path and path.rstrip("/").endswith("/callbacks"):
        return settings.rate_limit_callback_per_minute, "callback"
    if request.method in _MUTATION_METHODS:
        return settings.rate_limit_mutation_per_minute, "mutation"
    return settings.rate_limit_requests_per_minute, "default"
