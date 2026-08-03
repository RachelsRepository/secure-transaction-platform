"""JWT auth negative and positive path tests."""

from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from stip.infrastructure.config import Settings
from stip.main import create_app
from stip.presentation.auth import Scope, issue_access_token


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "environment": "test",
        "auth_enabled": True,
        "debug": False,
        "log_level": "WARNING",
        "database_url": "postgresql+asyncpg://stip:stip@localhost:5432/stip",
        "redis_url": "redis://localhost:6379/0",
        "jwt_secret": "unit-test-jwt-secret-at-least-32-bytes!!",
        "auth_client_id": "stip-local-client",
        "auth_client_secret": "stip-local-secret",
        "rate_limit_enabled": False,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def _app_with_state(settings: Settings) -> Any:
    from unittest.mock import AsyncMock

    app = create_app(settings=settings)
    session = AsyncMock()
    session.rollback = AsyncMock()
    session.commit = AsyncMock()
    session.close = AsyncMock()
    app.state.session_factory = MagicMock(return_value=session)
    return app


@pytest.mark.asyncio
async def test_credit_without_token_is_rejected() -> None:
    app = _app_with_state(_settings())
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/v1/transactions/credits",
            headers={"Idempotency-Key": "x"},
            json={
                "wallet_id": str(uuid4()),
                "actor_id": str(uuid4()),
                "amount_minor": 1,
            },
        )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_token_endpoint_issues_jwt() -> None:
    settings = _settings()
    app = _app_with_state(settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        tenant = uuid4()
        response = await client.post(
            "/v1/auth/token",
            json={
                "client_id": "stip-local-client",
                "client_secret": "stip-local-secret",
                "scopes": [Scope.WALLET_READ.value],
                "tenant_id": str(tenant),
            },
        )
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert "access_token" in body
    assert body["tenant_id"] == str(tenant)


@pytest.mark.asyncio
async def test_token_embeds_tenant_claim() -> None:
    settings = _settings()
    tenant = uuid4()
    actor = uuid4()
    token, _ = issue_access_token(
        settings,
        subject="client",
        actor_id=actor,
        tenant_id=tenant,
        scopes=[Scope.WALLET_READ],
    )
    from stip.presentation.auth import decode_access_token

    principal = decode_access_token(settings, token)
    assert principal.tenant_id == tenant
    assert principal.actor_id == actor
    assert principal.tenant_isolation_enabled is True


@pytest.mark.asyncio
async def test_insufficient_scope_is_forbidden() -> None:
    settings = _settings()
    token, _ = issue_access_token(
        settings,
        subject="client",
        actor_id=uuid4(),
        scopes=[Scope.WALLET_READ],
    )
    app = _app_with_state(settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/v1/transactions/credits",
            headers={"Idempotency-Key": "x", "Authorization": f"Bearer {token}"},
            json={
                "wallet_id": str(uuid4()),
                "actor_id": str(uuid4()),
                "amount_minor": 1,
            },
        )
    assert response.status_code == 403
