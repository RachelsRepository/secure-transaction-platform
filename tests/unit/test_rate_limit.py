"""Unit tests for rate limiting."""

from __future__ import annotations

import pytest

from stip.infrastructure.config import Settings
from stip.infrastructure.rate_limit import (
    InMemoryFixedWindowLimiter,
    RateLimitDecision,
    RedisFixedWindowLimiter,
)


@pytest.mark.asyncio
async def test_in_memory_fixed_window_blocks_after_limit() -> None:
    limiter = InMemoryFixedWindowLimiter()
    assert (await limiter.check("k", limit=2, window_seconds=60)).allowed is True
    assert (await limiter.check("k", limit=2, window_seconds=60)).allowed is True
    third = await limiter.check("k", limit=2, window_seconds=60)
    assert third.allowed is False
    assert third.decision == RateLimitDecision.REJECTED


@pytest.mark.asyncio
async def test_identities_are_isolated() -> None:
    limiter = InMemoryFixedWindowLimiter()
    assert (await limiter.check("a", limit=1, window_seconds=60)).allowed is True
    assert (await limiter.check("b", limit=1, window_seconds=60)).allowed is True
    assert (await limiter.check("a", limit=1, window_seconds=60)).allowed is False
    assert (await limiter.check("b", limit=1, window_seconds=60)).allowed is False


@pytest.mark.asyncio
async def test_redis_fail_closed_on_error() -> None:
    class BoomRedis:
        def register_script(self, _script: str) -> object:
            async def _run(*, keys: list[str], args: list[object]) -> int:
                raise ConnectionError("redis down")

            return _run

    limiter = RedisFixedWindowLimiter(BoomRedis(), fail_closed=True)  # type: ignore[arg-type]
    result = await limiter.check("k", limit=10, window_seconds=60)
    assert result.allowed is False
    assert result.decision == RateLimitDecision.FAIL_CLOSED


@pytest.mark.asyncio
async def test_redis_fail_open_on_error() -> None:
    class BoomRedis:
        def register_script(self, _script: str) -> object:
            async def _run(*, keys: list[str], args: list[object]) -> int:
                raise ConnectionError("redis down")

            return _run

    limiter = RedisFixedWindowLimiter(BoomRedis(), fail_closed=False)  # type: ignore[arg-type]
    result = await limiter.check("k", limit=10, window_seconds=60)
    assert result.allowed is True
    assert result.decision == RateLimitDecision.FAIL_OPEN


def test_rate_limit_settings_defaults() -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url="postgresql+asyncpg://stip:stip@localhost:5432/stip",
        redis_url="redis://localhost:6379/0",
        rate_limit_enabled=True,
    )
    assert settings.rate_limit_auth_per_minute == 20
    assert settings.rate_limit_callback_per_minute == 120
    assert settings.rate_limit_fail_closed is True
    assert settings.rate_limit_mutation_per_minute < settings.rate_limit_requests_per_minute
