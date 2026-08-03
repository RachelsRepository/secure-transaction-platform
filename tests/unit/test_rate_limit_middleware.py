"""Unit tests for health check helpers and rate-limit middleware routing."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from stip.infrastructure.config import Settings
from stip.infrastructure.health_checks import check_all_dependencies, check_kafka, check_redis
from stip.infrastructure.rate_limit import InMemoryFixedWindowLimiter
from stip.main import create_app


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "environment": "test",
        "auth_enabled": False,
        "rate_limit_enabled": True,
        "rate_limit_mutation_per_minute": 2,
        "rate_limit_requests_per_minute": 100,
        "rate_limit_auth_per_minute": 1,
        "debug": False,
        "log_level": "WARNING",
        "database_url": "postgresql+asyncpg://stip:stip@localhost:5432/stip",
        "redis_url": "redis://localhost:6379/0",
        "kafka_bootstrap_servers": "127.0.0.1:1",
    }
    values.update(overrides)
    return Settings(**values)


@pytest.mark.asyncio
async def test_check_redis_up_and_down() -> None:
    up = MagicMock()
    up.ping = AsyncMock(return_value=True)
    assert (await check_redis(up))["status"] == "up"

    down = MagicMock()
    down.ping = AsyncMock(side_effect=ConnectionError("down"))
    assert (await check_redis(down))["status"] == "down"


@pytest.mark.asyncio
async def test_check_kafka_invalid_and_unreachable() -> None:
    assert (await check_kafka("badhost"))["status"] == "down"
    assert (await check_kafka("127.0.0.1:1"))["status"] == "down"


@pytest.mark.asyncio
async def test_check_all_dependencies_without_redis() -> None:
    engine = MagicMock()

    async def _fake_db(_engine: Any, **_kwargs: Any) -> dict[str, str]:
        return {"status": "up"}

    import stip.infrastructure.health_checks as hc

    original = hc.check_database_connection
    hc.check_database_connection = _fake_db  # type: ignore[assignment]
    try:
        result = await check_all_dependencies(
            engine=engine,
            redis=None,
            kafka_bootstrap_servers="127.0.0.1:1",
        )
        assert result["redis"]["status"] == "down"
        assert result["database"]["status"] == "up"
    finally:
        hc.check_database_connection = original  # type: ignore[assignment]


@pytest.mark.asyncio
async def test_middleware_enforces_mutation_limit() -> None:
    app = create_app(settings=_settings())
    app.state.rate_limiter = InMemoryFixedWindowLimiter()
    app.state.engine = MagicMock()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Token endpoint uses auth bucket (limit 1)
        first = await client.post(
            "/v1/auth/token",
            json={"client_id": "stip-local-client", "client_secret": "stip-local-secret"},
        )
        second = await client.post(
            "/v1/auth/token",
            json={"client_id": "stip-local-client", "client_secret": "stip-local-secret"},
        )
        assert first.status_code in {200, 401}
        assert second.status_code == 429
