"""Unit tests for wallet HTTP API using an in-memory repository."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from stip.application.wallets.use_cases import (
    CreateWallet,
    DeleteWallet,
    GetWallet,
    ListWallets,
    UpdateWallet,
)
from stip.infrastructure.config import Settings
from stip.infrastructure.dependencies import get_session
from stip.main import create_app
from tests.fakes import InMemoryWalletRepository


def _test_settings() -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        auth_enabled=False,
        debug=False,
        log_level="WARNING",
        database_url="postgresql+asyncpg://stip:stip@localhost:5432/stip",
        redis_url="redis://localhost:6379/0",
        rate_limit_enabled=False,
    )


@pytest.fixture
async def api_client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncClient]:
    repository = InMemoryWalletRepository()

    def bind_create(_session: Any) -> CreateWallet:
        return CreateWallet(repository)

    def bind_get(_session: Any) -> GetWallet:
        return GetWallet(repository)

    def bind_list(_session: Any) -> ListWallets:
        return ListWallets(repository)

    def bind_update(_session: Any) -> UpdateWallet:
        return UpdateWallet(repository)

    def bind_delete(_session: Any) -> DeleteWallet:
        return DeleteWallet(repository)

    async def fake_session() -> AsyncIterator[object]:
        yield object()

    monkeypatch.setattr("stip.presentation.wallets.get_create_wallet", bind_create)
    monkeypatch.setattr("stip.presentation.wallets.get_get_wallet", bind_get)
    monkeypatch.setattr("stip.presentation.wallets.get_list_wallets", bind_list)
    monkeypatch.setattr("stip.presentation.wallets.get_update_wallet", bind_update)
    monkeypatch.setattr("stip.presentation.wallets.get_delete_wallet", bind_delete)

    app = create_app(settings=_test_settings())
    app.dependency_overrides[get_session] = fake_session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_wallet_crud_flow(api_client: AsyncClient) -> None:
    owner_id = str(uuid4())

    create_response = await api_client.post(
        "/v1/wallets",
        json={"owner_id": owner_id, "currency": "usd"},
    )
    assert create_response.status_code == 201
    created = create_response.json()
    assert created["currency"] == "USD"
    assert created["available_balance_minor"] == 0
    assert created["pending_balance_minor"] == 0
    assert created["status"] == "active"
    wallet_id = created["id"]

    get_response = await api_client.get(f"/v1/wallets/{wallet_id}")
    assert get_response.status_code == 200
    assert get_response.json()["id"] == wallet_id

    list_response = await api_client.get("/v1/wallets", params={"owner_id": owner_id})
    assert list_response.status_code == 200
    payload = list_response.json()
    assert payload["count"] == 1
    assert payload["items"][0]["id"] == wallet_id

    patch_response = await api_client.patch(
        f"/v1/wallets/{wallet_id}",
        json={"status": "frozen"},
    )
    assert patch_response.status_code == 200
    assert patch_response.json()["status"] == "frozen"

    close_response = await api_client.patch(
        f"/v1/wallets/{wallet_id}",
        json={"status": "closed"},
    )
    assert close_response.status_code == 200
    assert close_response.json()["status"] == "closed"

    delete_response = await api_client.delete(f"/v1/wallets/{wallet_id}")
    assert delete_response.status_code == 204

    missing = await api_client.get(f"/v1/wallets/{wallet_id}")
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_create_wallet_rejects_invalid_currency(api_client: AsyncClient) -> None:
    response = await api_client.post(
        "/v1/wallets",
        json={"owner_id": str(uuid4()), "currency": "US"},
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_openapi_includes_wallet_paths(api_client: AsyncClient) -> None:
    response = await api_client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/v1/wallets" in paths
    assert "/v1/wallets/{wallet_id}" in paths


@pytest.mark.asyncio
async def test_delete_active_wallet_conflicts(api_client: AsyncClient) -> None:
    create_response = await api_client.post(
        "/v1/wallets",
        json={"owner_id": str(uuid4()), "currency": "USD"},
    )
    wallet_id = create_response.json()["id"]
    delete_response = await api_client.delete(f"/v1/wallets/{wallet_id}")
    assert delete_response.status_code == 409
