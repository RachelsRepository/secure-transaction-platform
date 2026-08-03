"""Unit tests for health and readiness endpoints."""

from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from stip.infrastructure.config import Settings
from stip.main import create_app, lifespan


def _test_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "environment": "test",
        "auth_enabled": False,
        "debug": False,
        "log_level": "WARNING",
        "database_url": "postgresql+asyncpg://stip:stip@localhost:5432/stip",
        "redis_url": "redis://localhost:6379/0",
        "rate_limit_enabled": False,
        "kafka_bootstrap_servers": "localhost:19092",
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """HTTP client with app state pre-wired (no live database required)."""
    settings = _test_settings()
    mock_engine = MagicMock()
    mock_engine.dispose = AsyncMock()
    mock_session_factory = MagicMock()
    mock_redis = MagicMock()

    app = create_app(settings=settings)
    app.state.engine = mock_engine
    app.state.session_factory = mock_session_factory
    app.state.redis = mock_redis

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as async_client:
        yield async_client


@pytest.mark.asyncio
async def test_liveness_returns_ok(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_health_live_alias(client: AsyncClient) -> None:
    response = await client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_readiness_ok_when_all_dependencies_up(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_all(**_kwargs: Any) -> dict[str, dict[str, str]]:
        return {
            "database": {"status": "up"},
            "redis": {"status": "up"},
            "kafka": {"status": "up"},
        }

    monkeypatch.setattr("stip.presentation.health.check_all_dependencies", fake_all)

    response = await client.get("/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["checks"]["database"]["status"] == "up"
    assert body["checks"]["redis"]["status"] == "up"
    assert body["checks"]["kafka"]["status"] == "up"


@pytest.mark.asyncio
async def test_readiness_degraded_when_database_down(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_all(**_kwargs: Any) -> dict[str, dict[str, str]]:
        return {
            "database": {"status": "down", "error": "OperationalError"},
            "redis": {"status": "up"},
            "kafka": {"status": "up"},
        }

    monkeypatch.setattr("stip.presentation.health.check_all_dependencies", fake_all)

    response = await client.get("/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["checks"]["database"]["status"] == "down"
    assert body["checks"]["database"]["error"] == "OperationalError"


@pytest.mark.asyncio
async def test_readiness_degraded_when_redis_down(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_all(**_kwargs: Any) -> dict[str, dict[str, str]]:
        return {
            "database": {"status": "up"},
            "redis": {"status": "down", "error": "ConnectionError"},
            "kafka": {"status": "up"},
        }

    monkeypatch.setattr("stip.presentation.health.check_all_dependencies", fake_all)
    response = await client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["redis"]["status"] == "down"


@pytest.mark.asyncio
async def test_readiness_degraded_when_kafka_down(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_all(**_kwargs: Any) -> dict[str, dict[str, str]]:
        return {
            "database": {"status": "up"},
            "redis": {"status": "up"},
            "kafka": {"status": "down", "error": "TimeoutError"},
        }

    monkeypatch.setattr("stip.presentation.health.check_all_dependencies", fake_all)
    response = await client.get("/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["kafka"]["status"] == "down"


@pytest.mark.asyncio
async def test_liveness_ok_during_dependency_outage(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_all(**_kwargs: Any) -> dict[str, dict[str, str]]:
        return {
            "database": {"status": "down", "error": "OperationalError"},
            "redis": {"status": "down", "error": "ConnectionError"},
            "kafka": {"status": "down", "error": "TimeoutError"},
        }

    monkeypatch.setattr("stip.presentation.health.check_all_dependencies", fake_all)
    live = await client.get("/health/live")
    ready = await client.get("/ready")
    assert live.status_code == 200
    assert ready.status_code == 503


@pytest.mark.asyncio
async def test_openapi_docs_are_available(client: AsyncClient) -> None:
    response = await client.get("/openapi.json")
    assert response.status_code == 200
    payload = response.json()
    assert payload["info"]["title"] == "Secure Transaction Integration Platform"
    paths = payload["paths"]
    assert "/health" in paths
    assert "/ready" in paths


@pytest.mark.asyncio
async def test_lifespan_wires_and_disposes_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _test_settings()
    mock_engine = MagicMock()
    mock_engine.dispose = AsyncMock()
    mock_session_factory = MagicMock()
    mock_redis = MagicMock()
    mock_redis.aclose = AsyncMock()
    mock_redis.register_script = MagicMock(return_value=AsyncMock())

    monkeypatch.setattr("stip.main.create_engine", lambda *_a, **_k: mock_engine)
    monkeypatch.setattr(
        "stip.main.create_session_factory",
        lambda _engine: mock_session_factory,
    )
    monkeypatch.setattr(
        "stip.main.Redis.from_url",
        MagicMock(return_value=mock_redis),
    )

    app = create_app(settings=settings)
    async with lifespan(app):
        assert app.state.engine is mock_engine
        assert app.state.session_factory is mock_session_factory
        assert app.state.redis is mock_redis
        assert app.state.rate_limiter is not None

    mock_engine.dispose.assert_awaited_once()
    mock_redis.aclose.assert_awaited_once()
