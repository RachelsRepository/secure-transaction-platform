"""Cross-tenant ownership isolation matrix (Compose HTTP + Postgres)."""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from tests.support.compose_wait import NO_KEEPALIVE
from tests.support.http_auth import ALL_SCOPES, auth_headers, issue_token

pytestmark = pytest.mark.e2e

BASE_URL = os.environ.get("STIP_E2E_BASE_URL", "http://127.0.0.1:8000")


@pytest.fixture(scope="module")
def client() -> httpx.Client:
    with httpx.Client(base_url=BASE_URL, timeout=30.0, limits=NO_KEEPALIVE) as client:
        try:
            live = client.get("/health/live")
        except httpx.HTTPError as exc:
            pytest.skip(f"API not reachable: {exc}")
        if live.status_code != 200:
            pytest.skip("API not healthy")
        yield client


def _setup_tenants(client: httpx.Client) -> dict[str, object]:
    tenant_a = str(uuid.uuid4())
    tenant_b = str(uuid.uuid4())
    a = issue_token(client, tenant_id=tenant_a)
    b = issue_token(client, tenant_id=tenant_b)
    ha = auth_headers(a["access_token"])
    hb = auth_headers(b["access_token"])

    wa = client.post("/v1/wallets", json={"currency": "USD"}, headers=ha)
    wb = client.post("/v1/wallets", json={"currency": "USD"}, headers=hb)
    assert wa.status_code == 201, wa.text
    assert wb.status_code == 201, wb.text
    wallet_a = wa.json()["id"]
    wallet_b = wb.json()["id"]
    assert wa.json()["owner_id"] == tenant_a
    assert wb.json()["owner_id"] == tenant_b

    credit_a = client.post(
        "/v1/transactions/credits",
        json={"wallet_id": wallet_a, "actor_id": tenant_a, "amount_minor": 10_000},
        headers={**ha, "Idempotency-Key": f"iso-a-{uuid.uuid4()}"},
    )
    credit_b = client.post(
        "/v1/transactions/credits",
        json={"wallet_id": wallet_b, "actor_id": tenant_b, "amount_minor": 8_000},
        headers={**hb, "Idempotency-Key": f"iso-b-{uuid.uuid4()}"},
    )
    assert credit_a.status_code == 201, credit_a.text
    assert credit_b.status_code == 201, credit_b.text

    return {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "ha": ha,
        "hb": hb,
        "wallet_a": wallet_a,
        "wallet_b": wallet_b,
        "tx_a": credit_a.json()["id"],
        "tx_b": credit_b.json()["id"],
        "bal_a": 10_000,
        "bal_b": 8_000,
    }


def test_tenant_isolation_matrix(client: httpx.Client) -> None:
    ctx = _setup_tenants(client)
    ha = ctx["ha"]  # type: ignore[assignment]
    hb = ctx["hb"]  # type: ignore[assignment]
    wallet_a = ctx["wallet_a"]
    wallet_b = ctx["wallet_b"]
    tenant_a = ctx["tenant_a"]
    tenant_b = ctx["tenant_b"]
    tx_a = ctx["tx_a"]
    tx_b = ctx["tx_b"]

    # Same-tenant reads succeed.
    assert client.get(f"/v1/wallets/{wallet_a}", headers=ha).status_code == 200
    assert client.get(f"/v1/wallets/{wallet_b}", headers=hb).status_code == 200

    # Cross-tenant reads are not disclosed (404).
    assert client.get(f"/v1/wallets/{wallet_b}", headers=ha).status_code == 404
    assert client.get(f"/v1/wallets/{wallet_a}", headers=hb).status_code == 404
    assert client.get(f"/v1/transactions/{tx_b}", headers=ha).status_code == 404
    assert client.get(f"/v1/transactions/{tx_a}", headers=hb).status_code == 404
    assert client.get(f"/v1/wallets/{wallet_b}/transactions", headers=ha).status_code == 404

    # List wallets: tenant A cannot list B via query.
    listed = client.get("/v1/wallets", params={"owner_id": tenant_b}, headers=ha)
    assert listed.status_code == 404
    own_list = client.get("/v1/wallets", headers=ha)
    assert own_list.status_code == 200
    assert all(item["owner_id"] == tenant_a for item in own_list.json()["items"])

    # Cross-tenant mutations blocked; balances unchanged.
    for path, body in (
        (
            "/v1/transactions/credits",
            {"wallet_id": wallet_b, "actor_id": tenant_a, "amount_minor": 1},
        ),
        (
            "/v1/transactions/debits",
            {"wallet_id": wallet_b, "actor_id": tenant_a, "amount_minor": 1},
        ),
        (
            "/v1/transactions/transfers",
            {
                "source_wallet_id": wallet_b,
                "destination_wallet_id": wallet_a,
                "actor_id": tenant_a,
                "amount_minor": 1,
            },
        ),
        (
            "/v1/transactions/transfers",
            {
                "source_wallet_id": wallet_a,
                "destination_wallet_id": wallet_b,
                "actor_id": tenant_a,
                "amount_minor": 1,
            },
        ),
        (
            "/v1/holds",
            {"wallet_id": wallet_b, "actor_id": tenant_a, "amount_minor": 1},
        ),
        (
            "/v1/payments",
            {
                "wallet_id": wallet_b,
                "actor_id": tenant_a,
                "provider": "nexuspay",
                "amount_minor": 100,
                "currency": "USD",
                "reference": f"x-{uuid.uuid4()}",
            },
        ),
    ):
        response = client.post(
            path,
            json=body,
            headers={**ha, "Idempotency-Key": f"xiso-{uuid.uuid4()}"},
        )
        assert response.status_code in {403, 404}, (path, response.status_code, response.text)

    assert (
        client.get(f"/v1/wallets/{wallet_a}", headers=ha).json()["available_balance_minor"]
        == ctx["bal_a"]
    )
    assert (
        client.get(f"/v1/wallets/{wallet_b}", headers=hb).json()["available_balance_minor"]
        == ctx["bal_b"]
    )

    # Same textual idempotency key is isolated per tenant.
    shared_key = f"shared-key-{uuid.uuid4()}"
    r1 = client.post(
        "/v1/transactions/credits",
        json={"wallet_id": wallet_a, "actor_id": tenant_a, "amount_minor": 11},
        headers={**ha, "Idempotency-Key": shared_key},
    )
    r2 = client.post(
        "/v1/transactions/credits",
        json={"wallet_id": wallet_b, "actor_id": tenant_b, "amount_minor": 22},
        headers={**hb, "Idempotency-Key": shared_key},
    )
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["id"] != r2.json()["id"]
    assert r1.json()["amount_minor"] == 11
    assert r2.json()["amount_minor"] == 22

    # Forged tenant claim (unsigned / wrong secret) rejected.
    forged = (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJzdWIiOiJhdHRhY2tlciIsInRlbmFudF9pZCI6InRhbXBlciIsImFjdG9yX2lkIjoidGFtcGVyIn0."
        "invalid"
    )
    bad = client.get(
        f"/v1/wallets/{wallet_a}",
        headers={"Authorization": f"Bearer {forged}"},
    )
    assert bad.status_code == 401


def test_tenant_isolation_under_concurrency(client: httpx.Client) -> None:
    ctx = _setup_tenants(client)
    ha = ctx["ha"]
    hb = ctx["hb"]
    wallet_b = ctx["wallet_b"]

    def attempt_cross() -> int:
        response = client.post(
            "/v1/transactions/debits",
            json={
                "wallet_id": wallet_b,
                "actor_id": ctx["tenant_a"],
                "amount_minor": 1,
            },
            headers={**ha, "Idempotency-Key": f"conc-{uuid.uuid4()}"},  # type: ignore[dict-item]
        )
        return response.status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(lambda _: attempt_cross(), range(16)))
    # 403/404 = tenancy denial; 429 = rate-limited under load (still no mutation).
    assert all(code in {403, 404, 429} for code in codes), codes
    assert 201 not in codes
    assert (
        client.get(f"/v1/wallets/{wallet_b}", headers=hb).json()[  # type: ignore[arg-type]
            "available_balance_minor"
        ]
        == ctx["bal_b"]
    )


def test_admin_scope_does_not_bypass_wallet_tenancy(client: httpx.Client) -> None:
    tenant_a = str(uuid.uuid4())
    tenant_b = str(uuid.uuid4())
    a = issue_token(client, tenant_id=tenant_a, scopes=ALL_SCOPES)
    b = issue_token(client, tenant_id=tenant_b, scopes=["wallet:read", "wallet:write", "admin"])
    ha = auth_headers(a["access_token"])
    hb = auth_headers(b["access_token"])
    wa = client.post("/v1/wallets", json={"currency": "USD"}, headers=ha)
    assert wa.status_code == 201
    wallet_a = wa.json()["id"]
    # Tenant B has admin scope but must not read tenant A wallet.
    assert client.get(f"/v1/wallets/{wallet_a}", headers=hb).status_code == 404


def test_callback_false_tenant_metadata_cannot_spoof_ownership(client: httpx.Client) -> None:
    """Callback payload tenant/metadata must not redirect settlement to another tenant."""
    import json
    import os
    import time

    from stip.infrastructure.providers.http import sign_hmac_sha256

    secret = os.environ.get("STIP_NEXUSPAY_WEBHOOK_SECRET", "nexuspay-webhook-secret")
    tenant_a = str(uuid.uuid4())
    tenant_b = str(uuid.uuid4())
    a = issue_token(client, tenant_id=tenant_a)
    b = issue_token(client, tenant_id=tenant_b)
    ha = auth_headers(a["access_token"])
    hb = auth_headers(b["access_token"])

    wa = client.post("/v1/wallets", json={"currency": "USD"}, headers=ha)
    wb = client.post("/v1/wallets", json={"currency": "USD"}, headers=hb)
    assert wa.status_code == 201 and wb.status_code == 201
    wallet_a = wa.json()["id"]
    wallet_b = wb.json()["id"]

    fund = client.post(
        "/v1/transactions/credits",
        json={"wallet_id": wallet_a, "actor_id": tenant_a, "amount_minor": 5_000},
        headers={**ha, "Idempotency-Key": f"spoof-fund-{uuid.uuid4()}"},
    )
    assert fund.status_code == 201
    before_b = client.get(f"/v1/wallets/{wallet_b}", headers=hb).json()["available_balance_minor"]

    payment = client.post(
        "/v1/payments",
        json={
            "wallet_id": wallet_a,
            "actor_id": tenant_a,
            "provider": "nexuspay",
            "amount_minor": 250,
            "currency": "USD",
            "reference": f"spoof-{uuid.uuid4().hex[:8]}",
            "metadata": {"scenario": "pending", "tenant_id": tenant_b},
            "place_hold": True,
        },
        headers={**ha, "Idempotency-Key": f"spoof-pay-{uuid.uuid4()}"},
    )
    assert payment.status_code == 201, payment.text
    intent = payment.json()
    external_id = intent["external_payment_id"]
    assert external_id

    # Spoofed callback claims tenant B / wallet B in metadata; settlement must use intent.
    body = json.dumps(
        {
            "id": f"evt_spoof_{uuid.uuid4().hex[:8]}",
            "type": "charge.captured",
            "created_at": "2026-08-03T12:00:00+00:00",
            "data": {
                "id": external_id,
                "status": "captured",
                "amount": 250,
                "currency": "USD",
                "metadata": {"tenant_id": tenant_b, "wallet_id": wallet_b},
            },
        }
    ).encode()
    signature = sign_hmac_sha256(secret=secret, body=body)
    cb = client.post(
        "/v1/providers/nexuspay/callbacks",
        content=body,
        headers={"Content-Type": "application/json", "X-Nexus-Signature": signature},
    )
    assert cb.status_code == 200, cb.text
    assert cb.json()["duplicate"] is False

    deadline = time.time() + 20
    pending = None
    while time.time() < deadline:
        got_a = client.get(f"/v1/wallets/{wallet_a}", headers=ha).json()
        pending = got_a["pending_balance_minor"]
        if pending == 0:
            break
        time.sleep(0.25)
    assert pending == 0
    # Tenant B wallet unchanged — spoofed metadata did not authorize mutation.
    assert (
        client.get(f"/v1/wallets/{wallet_b}", headers=hb).json()["available_balance_minor"]
        == before_b
    )
    assert client.get(f"/v1/wallets/{wallet_a}", headers=hb).status_code == 404


def test_admin_reconcile_does_not_grant_tenant_wallet_access(client: httpx.Client) -> None:
    """Platform reconcile may run, but admin token still cannot read foreign wallets."""
    tenant_a = str(uuid.uuid4())
    tenant_admin = str(uuid.uuid4())
    a = issue_token(client, tenant_id=tenant_a)
    admin = issue_token(
        client,
        tenant_id=tenant_admin,
        scopes=["admin", "wallet:read", "wallet:write"],
    )
    ha = auth_headers(a["access_token"])
    hadmin = auth_headers(admin["access_token"])
    wa = client.post("/v1/wallets", json={"currency": "USD"}, headers=ha)
    assert wa.status_code == 201
    wallet_a = wa.json()["id"]

    recon = client.post("/v1/admin/reconcile", headers=hadmin)
    assert recon.status_code == 200, recon.text
    assert "checked" in recon.json()
    assert client.get(f"/v1/wallets/{wallet_a}", headers=hadmin).status_code == 404
