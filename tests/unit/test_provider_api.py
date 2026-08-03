"""HTTP API tests for provider endpoints."""

from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from stip.application.providers.retry import RetryPolicy
from stip.application.providers.use_cases import ProcessProviderCallback, ProviderResolver
from stip.domain.providers.models import ProviderName
from stip.infrastructure.config import Settings
from stip.infrastructure.dependencies import get_process_provider_callback, get_session
from stip.infrastructure.providers.http import sign_hmac_sha256
from stip.infrastructure.providers.nexuspay import NexusPayAdapter
from stip.infrastructure.providers.retrying import RetryingPaymentProvider
from stip.main import create_app
from tests.unit.test_provider_callbacks import InMemoryCallbackRepository


def _settings() -> Settings:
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
async def api_client() -> AsyncIterator[AsyncClient]:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if request.method == "POST" and request.url.path == "/v1/charges":
            if calls["n"] == 1:
                return httpx.Response(503, text="busy")
            return httpx.Response(
                200,
                json={
                    "id": "ch_api",
                    "status": "captured",
                    "amount": 1000,
                    "currency": "usd",
                    "merchant_ref": "order-1",
                },
            )
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "id": "ch_api",
                    "status": "captured",
                    "amount": 1000,
                    "currency": "usd",
                    "merchant_ref": "order-1",
                },
            )
        return httpx.Response(404, text="missing")

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://nexuspay.test",
    )
    adapter = NexusPayAdapter(client, api_key="k", webhook_secret="secret")
    resolver = ProviderResolver(
        {
            ProviderName.NEXUSPAY: RetryingPaymentProvider(
                adapter,
                RetryPolicy(
                    max_attempts=3,
                    base_delay_seconds=0,
                    max_delay_seconds=0,
                    jitter=False,
                ),
            )
        }
    )
    callbacks = InMemoryCallbackRepository()

    async def fake_session() -> AsyncIterator[object]:
        yield object()

    def fake_process_callback() -> ProcessProviderCallback:
        return ProcessProviderCallback(resolver, callbacks)

    app = create_app(settings=_settings())
    await app.state.provider_container.aclose()
    app.state.provider_resolver = resolver
    app.dependency_overrides[get_session] = fake_session
    app.dependency_overrides[get_process_provider_callback] = fake_process_callback

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()
    await client.aclose()


@pytest.mark.asyncio
async def test_list_and_create_provider_payment(api_client: AsyncClient) -> None:
    listed = await api_client.get("/v1/providers")
    assert listed.status_code == 200
    assert "nexuspay" in listed.json()["items"]

    created = await api_client.post(
        "/v1/providers/nexuspay/payments",
        json={
            "amount_minor": 1000,
            "currency": "USD",
            "reference": "order-1",
        },
        headers={"Idempotency-Key": "prov-1"},
    )
    assert created.status_code == 201
    assert created.json()["external_id"] == "ch_api"

    fetched = await api_client.get("/v1/providers/nexuspay/payments/ch_api")
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "succeeded"


@pytest.mark.asyncio
async def test_provider_callback_duplicate_via_http(api_client: AsyncClient) -> None:
    import json

    body = {
        "id": "evt_http",
        "type": "charge.captured",
        "created_at": "2026-07-28T12:00:00+00:00",
        "data": {"id": "ch_api", "status": "captured", "amount": 1000, "currency": "USD"},
    }
    raw = json.dumps(body).encode()
    headers = {"X-Nexus-Signature": sign_hmac_sha256(secret="secret", body=raw)}

    first = await api_client.post("/v1/providers/nexuspay/callbacks", content=raw, headers=headers)
    second = await api_client.post("/v1/providers/nexuspay/callbacks", content=raw, headers=headers)
    assert first.status_code == 200
    assert first.json()["duplicate"] is False
    assert second.json()["duplicate"] is True


@pytest.mark.asyncio
async def test_openapi_includes_provider_paths(api_client: AsyncClient) -> None:
    paths = (await api_client.get("/openapi.json")).json()["paths"]
    assert "/v1/providers" in paths
    assert "/v1/providers/{provider}/payments" in paths
    assert "/v1/providers/{provider}/callbacks" in paths
