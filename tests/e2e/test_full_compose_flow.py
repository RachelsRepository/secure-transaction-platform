"""Full Compose HTTP e2e covering ledger, provider, reconcile, restart."""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any

import httpx
import pytest

from stip.infrastructure.providers.http import sign_hmac_sha256
from tests.support.compose_wait import NO_KEEPALIVE
from tests.support.http_auth import auth_headers, issue_token

pytestmark = pytest.mark.e2e

BASE_URL = os.environ.get("STIP_E2E_BASE_URL", "http://127.0.0.1:8000")
PROVIDER_URL = os.environ.get("STIP_E2E_PROVIDER_URL", "http://127.0.0.1:8090")
WEBHOOK_SECRET = os.environ.get("STIP_NEXUSPAY_WEBHOOK_SECRET", "nexuspay-webhook-secret")


@pytest.fixture(scope="module")
def client() -> httpx.Client:
    with httpx.Client(base_url=BASE_URL, timeout=45.0, limits=NO_KEEPALIVE) as client:
        try:
            live = client.get("/health/live")
            ready = client.get("/health/ready")
            provider = httpx.get(f"{PROVIDER_URL}/health/live", timeout=5.0)
        except httpx.HTTPError as exc:
            pytest.skip(f"stack not reachable: {exc}")
        if live.status_code != 200 or ready.status_code != 200 or provider.status_code != 200:
            pytest.skip("API/provider not ready")
        yield client


def _token(client: httpx.Client, *, tenant_id: str | None = None) -> dict:
    return issue_token(client, tenant_id=tenant_id)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _wait_pending_zero(
    client: httpx.Client,
    headers: dict[str, str],
    wallet_id: str,
    *,
    timeout: float = 25.0,
) -> dict[str, Any]:
    deadline = time.time() + timeout
    last: dict[str, Any] = {}
    while time.time() < deadline:
        got = client.get(f"/v1/wallets/{wallet_id}", headers=headers)
        assert got.status_code == 200
        last = got.json()
        if last["pending_balance_minor"] == 0:
            return last
        time.sleep(0.3)
    return last


def test_e2e_full_money_and_provider_lifecycle(client: httpx.Client) -> None:
    issued = _token(client)
    token = issued["access_token"]
    headers = auth_headers(token)
    actor_id = issued["tenant_id"]

    assert client.get("/health/live").status_code == 200
    assert client.get("/metrics").status_code == 200

    w1 = client.post(
        "/v1/wallets",
        json={"currency": "USD"},
        headers=headers,
    )
    w2 = client.post(
        "/v1/wallets",
        json={"currency": "USD"},
        headers=headers,
    )
    assert w1.status_code == 201 and w2.status_code == 201
    wallet_a = w1.json()["id"]
    wallet_b = w2.json()["id"]

    def credit(wid: str, amount: int, key: str) -> None:
        response = client.post(
            "/v1/transactions/credits",
            json={"wallet_id": wid, "actor_id": actor_id, "amount_minor": amount},
            headers={**headers, "Idempotency-Key": key},
        )
        assert response.status_code == 201, response.text

    credit(wallet_a, 20_000, f"full-credit-a-{uuid.uuid4()}")
    credit(wallet_b, 1_000, f"full-credit-b-{uuid.uuid4()}")

    debit = client.post(
        "/v1/transactions/debits",
        json={"wallet_id": wallet_a, "actor_id": actor_id, "amount_minor": 500},
        headers={**headers, "Idempotency-Key": f"full-debit-{uuid.uuid4()}"},
    )
    assert debit.status_code == 201
    debit_id = debit.json()["id"]

    xfer = client.post(
        "/v1/transactions/transfers",
        json={
            "source_wallet_id": wallet_a,
            "destination_wallet_id": wallet_b,
            "actor_id": actor_id,
            "amount_minor": 250,
        },
        headers={**headers, "Idempotency-Key": f"full-xfer-{uuid.uuid4()}"},
    )
    assert xfer.status_code == 201, xfer.text

    hold = client.post(
        "/v1/holds",
        json={"wallet_id": wallet_a, "actor_id": actor_id, "amount_minor": 1_000},
        headers={**headers, "Idempotency-Key": f"full-hold-{uuid.uuid4()}"},
    )
    assert hold.status_code == 201, hold.text
    hold_id = hold.json()["id"]
    cap = client.post(
        f"/v1/holds/{hold_id}/capture",
        json={"actor_id": actor_id, "amount_minor": 400},
        headers={**headers, "Idempotency-Key": f"full-cap-{uuid.uuid4()}"},
    )
    assert cap.status_code == 200
    rel = client.post(
        f"/v1/holds/{hold_id}/release",
        json={"actor_id": actor_id},
        headers={**headers, "Idempotency-Key": f"full-rel-{uuid.uuid4()}"},
    )
    assert rel.status_code == 200
    assert rel.json()["remaining_minor"] == 0

    # Live provider settlement + duplicate callback
    pay = client.post(
        "/v1/payments",
        json={
            "wallet_id": wallet_a,
            "actor_id": actor_id,
            "provider": "nexuspay",
            "amount_minor": 800,
            "currency": "USD",
            "reference": f"settled-{uuid.uuid4().hex[:8]}",
            "metadata": {"scenario": "settled"},
            "place_hold": True,
        },
        headers={**headers, "Idempotency-Key": f"full-pay-{uuid.uuid4()}"},
    )
    assert pay.status_code == 201, pay.text
    external_id = pay.json()["external_payment_id"]
    assert external_id
    settled = _wait_pending_zero(client, headers, wallet_a)
    assert settled["pending_balance_minor"] == 0

    body = json.dumps(
        {
            "id": f"evt_replay_{uuid.uuid4().hex[:8]}",
            "type": "charge.captured",
            "created_at": "2026-08-02T12:00:00+00:00",
            "data": {
                "id": external_id,
                "status": "captured",
                "amount": 800,
                "currency": "usd",
            },
        },
        separators=(",", ":"),
    ).encode()
    signature = sign_hmac_sha256(secret=WEBHOOK_SECRET, body=body)
    first = client.post(
        "/v1/providers/nexuspay/callbacks",
        content=body,
        headers={"Content-Type": "application/json", "X-Nexus-Signature": signature},
    )
    second = client.post(
        "/v1/providers/nexuspay/callbacks",
        content=body,
        headers={"Content-Type": "application/json", "X-Nexus-Signature": signature},
    )
    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["duplicate"] is True
    after_replay = client.get(f"/v1/wallets/{wallet_a}", headers=headers).json()
    assert after_replay["available_balance_minor"] == settled["available_balance_minor"]

    # Delayed / missing callback recovered by reconciliation
    delayed = client.post(
        "/v1/payments",
        json={
            "wallet_id": wallet_a,
            "actor_id": actor_id,
            "provider": "nexuspay",
            "amount_minor": 300,
            "currency": "USD",
            "reference": f"pending-{uuid.uuid4().hex[:8]}",
            "metadata": {"scenario": "pending"},
            "place_hold": True,
        },
        headers={**headers, "Idempotency-Key": f"full-delay-{uuid.uuid4()}"},
    )
    assert delayed.status_code == 201, delayed.text
    delayed_ext = delayed.json()["external_payment_id"]
    mark = httpx.post(
        f"{PROVIDER_URL}/admin/mark-status/{delayed_ext}",
        json={"status": "captured"},
        timeout=10.0,
    )
    assert mark.status_code == 200, mark.text
    recon = client.post("/v1/admin/reconcile", headers=headers)
    assert recon.status_code == 200, recon.text
    assert recon.json()["corrected"] >= 1
    delayed_wallet = _wait_pending_zero(client, headers, wallet_a, timeout=10)
    assert delayed_wallet["pending_balance_minor"] == 0

    # Provider error scenarios leave recoverable state (no partial commit)
    before_err = client.get(f"/v1/wallets/{wallet_a}", headers=headers).json()
    error_cases = (
        ("rate_limited", {400, 429, 502, 503}),
        ("server_error", {400, 502, 503, 500}),
    )
    for scenario, expect_status in error_cases:
        err = client.post(
            "/v1/payments",
            json={
                "wallet_id": wallet_a,
                "actor_id": actor_id,
                "provider": "nexuspay",
                "amount_minor": 50,
                "currency": "USD",
                "reference": f"{scenario}-{uuid.uuid4().hex[:8]}",
                "metadata": {"scenario": scenario},
                "place_hold": True,
            },
            headers={**headers, "Idempotency-Key": f"full-err-{scenario}-{uuid.uuid4()}"},
        )
        assert err.status_code in expect_status | {500}, err.text
        after_err = client.get(f"/v1/wallets/{wallet_a}", headers=headers).json()
        assert after_err["available_balance_minor"] == before_err["available_balance_minor"]
        assert after_err["pending_balance_minor"] == before_err["pending_balance_minor"]

    # Refund settled debit path
    refund = client.post(
        "/v1/transactions/refunds",
        json={
            "wallet_id": wallet_a,
            "actor_id": actor_id,
            "amount_minor": 100,
            "related_transaction_id": debit_id,
        },
        headers={**headers, "Idempotency-Key": f"full-refund-{uuid.uuid4()}"},
    )
    assert refund.status_code == 201, refund.text

    # Idempotent credit replay
    idem_key = f"full-idem-{uuid.uuid4()}"
    c1 = client.post(
        "/v1/transactions/credits",
        json={"wallet_id": wallet_b, "actor_id": actor_id, "amount_minor": 10},
        headers={**headers, "Idempotency-Key": idem_key},
    )
    c2 = client.post(
        "/v1/transactions/credits",
        json={"wallet_id": wallet_b, "actor_id": actor_id, "amount_minor": 10},
        headers={**headers, "Idempotency-Key": idem_key},
    )
    assert c1.status_code == 201 and c2.status_code == 201
    assert c1.json()["id"] == c2.json()["id"]

    for wid in (wallet_a, wallet_b):
        got = client.get(f"/v1/wallets/{wid}", headers=headers)
        assert got.status_code == 200
        body = got.json()
        assert body["available_balance_minor"] >= 0
        assert body["pending_balance_minor"] >= 0
