"""Redis-backed rate limiter integration tests."""

from __future__ import annotations

import os
import uuid

import pytest
from redis.asyncio import Redis

from stip.infrastructure.rate_limit import RateLimitDecision, RedisFixedWindowLimiter

pytestmark = pytest.mark.integration


@pytest.fixture
async def redis_client() -> Redis:
    candidates = [
        os.environ.get("STIP_REDIS_URL", ""),
        "redis://localhost:16379/0",  # Compose host mapping
        "redis://localhost:6379/0",
    ]
    last_exc: Exception | None = None
    for url in candidates:
        if not url:
            continue
        client = Redis.from_url(url, decode_responses=False)
        try:
            await client.ping()
            yield client
            await client.aclose()
            return
        except Exception as exc:  # pragma: no cover - environment dependent
            last_exc = exc
            await client.aclose()
    pytest.skip(f"Redis not available: {last_exc}")


@pytest.mark.asyncio
async def test_two_limiters_share_redis_state(redis_client: Redis) -> None:
    prefix = f"stip:test:rl:{uuid.uuid4().hex}"
    a = RedisFixedWindowLimiter(redis_client, key_prefix=prefix, fail_closed=True)
    b = RedisFixedWindowLimiter(redis_client, key_prefix=prefix, fail_closed=True)
    key = "mutation:shared"
    assert (await a.check(key, limit=2, window_seconds=60)).allowed
    assert (await b.check(key, limit=2, window_seconds=60)).allowed
    rejected = await a.check(key, limit=2, window_seconds=60)
    assert rejected.allowed is False
    assert rejected.decision == RateLimitDecision.REJECTED


@pytest.mark.asyncio
async def test_window_expiry_resets(redis_client: Redis) -> None:
    prefix = f"stip:test:rl:{uuid.uuid4().hex}"
    limiter = RedisFixedWindowLimiter(redis_client, key_prefix=prefix, fail_closed=True)
    key = "reset"
    assert (await limiter.check(key, limit=1, window_seconds=1)).allowed
    assert (await limiter.check(key, limit=1, window_seconds=1)).allowed is False
    # Force expiry by deleting the key (simulates window end).
    await redis_client.delete(f"{prefix}:{key}")
    assert (await limiter.check(key, limit=1, window_seconds=1)).allowed


@pytest.mark.asyncio
async def test_identities_isolated_in_redis(redis_client: Redis) -> None:
    prefix = f"stip:test:rl:{uuid.uuid4().hex}"
    limiter = RedisFixedWindowLimiter(redis_client, key_prefix=prefix, fail_closed=True)
    assert (await limiter.check("mutation:alice", limit=1, window_seconds=60)).allowed
    assert (await limiter.check("mutation:bob", limit=1, window_seconds=60)).allowed
    assert (await limiter.check("mutation:alice", limit=1, window_seconds=60)).allowed is False
