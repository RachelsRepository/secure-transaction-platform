"""Compose-level HTTP end-to-end tests against a running stack.

Requires: ``docker compose up -d --build`` with API on localhost:8000.

Run: ``uv run pytest tests/e2e -m e2e -q``
"""

from __future__ import annotations

import json
import os
import uuid
from typing import Any

import httpx
import pytest

from stip.infrastructure.providers.http import sign_hmac_sha256
from tests.support.compose_wait import NO_KEEPALIVE
from tests.support.http_auth import auth_headers, issue_token

pytestmark = pytest.mark.e2e

BASE_URL = os.environ.get("STIP_E2E_BASE_URL", "http://127.0.0.1:8000")
WEBHOOK_SECRET = os.environ.get("STIP_NEXUSPAY_WEBHOOK_SECRET", "nexuspay-webhook-secret")


@pytest.fixture(scope="module")
def client() -> httpx.Client:
    with httpx.Client(base_url=BASE_URL, timeout=30.0, limits=NO_KEEPALIVE) as client:
        try:
            live = client.get("/health/live")
        except httpx.HTTPError as exc:
            pytest.skip(f"API not reachable at {BASE_URL}: {exc}")
        if live.status_code != 200:
            pytest.skip(f"API not healthy: {live.status_code}")
        yield client


def _token(client: httpx.Client, *, tenant_id: str | None = None) -> dict:
    return issue_token(client, tenant_id=tenant_id)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_e2e_readiness_postgres_redis_kafka_up(client: httpx.Client) -> None:
    """Live dependency readiness requires Compose (API + Postgres + Redis + Kafka)."""
    live = client.get("/health/live")
    assert live.status_code == 200
    ready = client.get("/health/ready")
    body = ready.json()
    assert ready.status_code == 200, body
    assert body["status"] == "ok"
    for name in ("database", "redis", "kafka"):
        assert body["checks"][name]["status"] == "up", body


def test_e2e_money_lifecycle(client: httpx.Client) -> None:
    issued = _token(client)
    token = issued["access_token"]
    headers = auth_headers(token)
    actor_id = issued["tenant_id"]

    # Unauthenticated credit rejected
    denied = client.post(
        "/v1/transactions/credits",
        json={
            "wallet_id": str(uuid.uuid4()),
            "actor_id": actor_id,
            "amount_minor": 100,
        },
        headers={"Idempotency-Key": "deny-1"},
    )
    assert denied.status_code == 401

    # Health / metrics
    assert client.get("/health/live").status_code == 200
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert client.get("/metrics").status_code == 200

    # Create wallets
    w1 = client.post(
        "/v1/wallets",
        json={"currency": "USD"},
        headers=headers,
    )
    assert w1.status_code == 201, w1.text
    wallet_a = w1.json()["id"]

    w2 = client.post(
        "/v1/wallets",
        json={"currency": "USD"},
        headers=headers,
    )
    assert w2.status_code == 201
    wallet_b = w2.json()["id"]

    def credit(wallet_id: str, amount: int, key: str) -> dict[str, Any]:
        response = client.post(
            "/v1/transactions/credits",
            json={"wallet_id": wallet_id, "actor_id": actor_id, "amount_minor": amount},
            headers={**headers, "Idempotency-Key": key},
        )
        assert response.status_code == 201, response.text
        return response.json()

    credit(wallet_a, 10_000, "e2e-credit-a")
    credit(wallet_b, 1_000, "e2e-credit-b")

    # Debit
    debit = client.post(
        "/v1/transactions/debits",
        json={"wallet_id": wallet_a, "actor_id": actor_id, "amount_minor": 500},
        headers={**headers, "Idempotency-Key": "e2e-debit-1"},
    )
    assert debit.status_code == 201

    # Transfer
    transfer = client.post(
        "/v1/transactions/transfers",
        json={
            "source_wallet_id": wallet_a,
            "destination_wallet_id": wallet_b,
            "actor_id": actor_id,
            "amount_minor": 250,
        },
        headers={**headers, "Idempotency-Key": "e2e-xfer-1"},
    )
    assert transfer.status_code == 201, transfer.text

    # Hold / partial capture / release
    hold = client.post(
        "/v1/holds",
        json={"wallet_id": wallet_a, "actor_id": actor_id, "amount_minor": 1000},
        headers={**headers, "Idempotency-Key": "e2e-hold-1"},
    )
    assert hold.status_code == 201, hold.text
    hold_id = hold.json()["id"]
    assert hold.json()["wallet_pending_balance_minor"] >= 1000

    cap = client.post(
        f"/v1/holds/{hold_id}/capture",
        json={"actor_id": actor_id, "amount_minor": 400},
        headers={**headers, "Idempotency-Key": "e2e-cap-1"},
    )
    assert cap.status_code == 200, cap.text
    assert cap.json()["captured_minor"] == 400

    # Duplicate capture key
    cap2 = client.post(
        f"/v1/holds/{hold_id}/capture",
        json={"actor_id": actor_id, "amount_minor": 400},
        headers={**headers, "Idempotency-Key": "e2e-cap-1"},
    )
    assert cap2.status_code == 200
    assert cap2.json()["idempotent_replay"] is True

    rel = client.post(
        f"/v1/holds/{hold_id}/release",
        json={"actor_id": actor_id},
        headers={**headers, "Idempotency-Key": "e2e-rel-1"},
    )
    assert rel.status_code == 200, rel.text
    assert rel.json()["remaining_minor"] == 0

    # Overflow rejected with 422
    overflow = client.post(
        "/v1/transactions/credits",
        json={
            "wallet_id": wallet_a,
            "actor_id": actor_id,
            "amount_minor": 9_223_372_036_854_775_807,
        },
        headers={**headers, "Idempotency-Key": "e2e-overflow"},
    )
    assert overflow.status_code == 422

    # Final wallet balances non-negative
    for wid in (wallet_a, wallet_b):
        got = client.get(f"/v1/wallets/{wid}", headers=headers)
        assert got.status_code == 200
        body = got.json()
        assert body["available_balance_minor"] >= 0
        assert body["pending_balance_minor"] >= 0


def test_e2e_callback_idempotency_without_intent(client: httpx.Client) -> None:
    """Signed callback is accepted and duplicate-suppressed even without a linked intent."""
    body = json.dumps(
        {
            "id": f"evt_e2e_{uuid.uuid4().hex[:8]}",
            "type": "charge.captured",
            "created_at": "2026-07-28T12:00:00+00:00",
            "data": {
                "id": f"ch_e2e_{uuid.uuid4().hex[:8]}",
                "status": "captured",
                "amount": 100,
                "currency": "USD",
            },
        }
    ).encode()
    signature = sign_hmac_sha256(secret=WEBHOOK_SECRET, body=body)
    first = client.post(
        "/v1/providers/nexuspay/callbacks",
        content=body,
        headers={"Content-Type": "application/json", "X-Nexus-Signature": signature},
    )
    assert first.status_code == 200, first.text
    assert first.json()["duplicate"] is False
    second = client.post(
        "/v1/providers/nexuspay/callbacks",
        content=body,
        headers={"Content-Type": "application/json", "X-Nexus-Signature": signature},
    )
    assert second.status_code == 200
    assert second.json()["duplicate"] is True
    assert second.json()["id"] == first.json()["id"]
