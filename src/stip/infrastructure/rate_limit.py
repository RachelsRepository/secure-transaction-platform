"""Redis-backed fixed-window rate limiting with atomic INCR/EXPIRE."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from redis.asyncio import Redis

from stip.presentation.metrics import (
    RATE_LIMIT_ALLOWED,
    RATE_LIMIT_POLICY_EVENTS,
    RATE_LIMIT_REDIS_ERRORS,
    RATE_LIMIT_REJECTED,
)

# Atomic fixed-window: INCR then set EXPIRE only on first hit.
_FIXED_WINDOW_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return current
"""


class RateLimitDecision(StrEnum):
    ALLOWED = "allowed"
    REJECTED = "rejected"
    FAIL_OPEN = "fail_open"
    FAIL_CLOSED = "fail_closed"


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    allowed: bool
    decision: RateLimitDecision
    count: int | None = None
    limit: int | None = None


class RateLimiter(Protocol):
    async def check(
        self,
        key: str,
        *,
        limit: int,
        window_seconds: int,
        fail_closed: bool | None = None,
    ) -> RateLimitResult: ...


class RedisFixedWindowLimiter:
    """Shared fixed-window limiter safe across API replicas."""

    def __init__(
        self,
        redis: Redis[bytes],
        *,
        key_prefix: str = "stip:rl",
        fail_closed: bool = True,
    ) -> None:
        self._redis = redis
        self._prefix = key_prefix
        self._fail_closed = fail_closed
        self._script = redis.register_script(_FIXED_WINDOW_LUA)

    async def check(
        self,
        key: str,
        *,
        limit: int,
        window_seconds: int,
        fail_closed: bool | None = None,
    ) -> RateLimitResult:
        redis_key = f"{self._prefix}:{key}"
        policy_fail_closed = self._fail_closed if fail_closed is None else fail_closed
        try:
            count = int(await self._script(keys=[redis_key], args=[int(window_seconds)]))
        except Exception:
            RATE_LIMIT_REDIS_ERRORS.inc()
            if policy_fail_closed:
                RATE_LIMIT_POLICY_EVENTS.labels(policy="fail_closed").inc()
                return RateLimitResult(allowed=False, decision=RateLimitDecision.FAIL_CLOSED)
            RATE_LIMIT_POLICY_EVENTS.labels(policy="fail_open").inc()
            return RateLimitResult(allowed=True, decision=RateLimitDecision.FAIL_OPEN)

        if count > limit:
            RATE_LIMIT_REJECTED.labels(decision="rejected").inc()
            return RateLimitResult(
                allowed=False,
                decision=RateLimitDecision.REJECTED,
                count=count,
                limit=limit,
            )
        RATE_LIMIT_ALLOWED.inc()
        return RateLimitResult(
            allowed=True,
            decision=RateLimitDecision.ALLOWED,
            count=count,
            limit=limit,
        )


class InMemoryFixedWindowLimiter:
    """Test double mirroring Redis fixed-window semantics (not for multi-process)."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}

    async def check(
        self,
        key: str,
        *,
        limit: int,
        window_seconds: int,
        fail_closed: bool | None = None,
    ) -> RateLimitResult:
        _ = window_seconds, fail_closed
        count = self._counts.get(key, 0) + 1
        self._counts[key] = count
        if count > limit:
            RATE_LIMIT_REJECTED.labels(decision="rejected").inc()
            return RateLimitResult(
                allowed=False,
                decision=RateLimitDecision.REJECTED,
                count=count,
                limit=limit,
            )
        RATE_LIMIT_ALLOWED.inc()
        return RateLimitResult(
            allowed=True,
            decision=RateLimitDecision.ALLOWED,
            count=count,
            limit=limit,
        )
