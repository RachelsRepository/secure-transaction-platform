"""Compose e2e: live fictional provider payment + callback settlement."""

from __future__ import annotations

import os
import time
import uuid
from typing import Any

import httpx
import pytest

from tests.support.compose_wait import NO_KEEPALIVE
from tests.support.http_auth import auth_headers, issue_token

pytestmark = pytest.mark.e2e

BASE_URL = os.environ.get("STIP_E2E_BASE_URL", "http://127.0.0.1:8000")
PROVIDER_URL = os.environ.get("STIP_E2E_PROVIDER_URL", "http://127.0.0.1:8090")


@pytest.fixture(scope="module")
def client() -> httpx.Client:
    with httpx.Client(base_url=BASE_URL, timeout=30.0, limits=NO_KEEPALIVE) as client:
        try:
            live = client.get("/health/live")
            provider = httpx.get(f"{PROVIDER_URL}/health/live", timeout=5.0)
        except httpx.HTTPError as exc:
            pytest.skip(f"stack not reachable: {exc}")
        if live.status_code != 200 or provider.status_code != 200:
            pytest.skip("API or fictional provider not healthy")
        yield client


def _token(client: httpx.Client, *, tenant_id: str | None = None) -> dict:
    return issue_token(client, tenant_id=tenant_id)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _wait_settled(client: httpx.Client, headers: dict[str, str], wallet_id: str) -> dict[str, Any]:
    deadline = time.time() + 20
    last: dict[str, Any] = {}
    while time.time() < deadline:
        got = client.get(f"/v1/wallets/{wallet_id}", headers=headers)
        assert got.status_code == 200
        last = got.json()
        if last["pending_balance_minor"] == 0:
            return last
        time.sleep(0.25)
    return last


def test_e2e_live_provider_payment_settlement(client: httpx.Client) -> None:
    issued = _token(client)
    token = issued["access_token"]
    headers = auth_headers(token)
    actor_id = issued["tenant_id"]

    wallet = client.post(
        "/v1/wallets",
        json={"currency": "USD"},
        headers=headers,
    )
    assert wallet.status_code == 201, wallet.text
    wallet_id = wallet.json()["id"]

    credit = client.post(
        "/v1/transactions/credits",
        json={"wallet_id": wallet_id, "actor_id": actor_id, "amount_minor": 5_000},
        headers={**headers, "Idempotency-Key": f"pay-credit-{uuid.uuid4()}"},
    )
    assert credit.status_code == 201, credit.text

    payment = client.post(
        "/v1/payments",
        json={
            "wallet_id": wallet_id,
            "actor_id": actor_id,
            "provider": "nexuspay",
            "amount_minor": 750,
            "currency": "USD",
            "reference": f"settled-{uuid.uuid4().hex[:8]}",
            "metadata": {"scenario": "settled"},
            "place_hold": True,
        },
        headers={**headers, "Idempotency-Key": f"pay-{uuid.uuid4()}"},
    )
    assert payment.status_code == 201, payment.text
    body = payment.json()
    assert body["external_payment_id"]
    assert body["external_payment_id"].startswith("nx_")
    assert body["hold_id"] is not None

    # Provider received the charge
    provider_get = httpx.get(
        f"{PROVIDER_URL}/v1/charges/{body['external_payment_id']}",
        headers={"Authorization": "Bearer nexuspay-test-key"},
        timeout=10.0,
    )
    assert provider_get.status_code == 200, provider_get.text

    settled_wallet = _wait_settled(client, headers, wallet_id)
    assert settled_wallet["pending_balance_minor"] == 0
    assert settled_wallet["available_balance_minor"] == 5_000 - 750

    ready = client.get("/health/ready")
    assert ready.status_code == 200
    checks = ready.json()["checks"]
    assert checks["database"]["status"] == "up"
    assert checks["redis"]["status"] == "up"
    assert checks["kafka"]["status"] == "up"
