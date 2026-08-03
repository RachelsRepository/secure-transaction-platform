"""Automated chaos/recovery suite against a running Compose stack.

Requires Docker Compose services. Cleans up by restoring stopped services.

Run: ``uv run pytest tests/chaos -m chaos -q``
"""

from __future__ import annotations

import time
import uuid

import httpx
import pytest

from tests.support.compose_wait import (
    BASE_URL,
    NO_KEEPALIVE,
    wait_api_recovered,
    wait_live,
    wait_ready,
)
from tests.support.compose_wait import (
    compose as _compose,
)
from tests.support.http_auth import auth_headers, issue_token

pytestmark = pytest.mark.chaos


@pytest.fixture(scope="module")
def client() -> httpx.Client:
    try:
        wait_live(timeout=30)
    except AssertionError as exc:
        pytest.skip(f"API not available for chaos tests: {exc}")
    # No keep-alive: survives API process restarts without stale sockets.
    with httpx.Client(base_url=BASE_URL, timeout=30.0, limits=NO_KEEPALIVE) as client:
        yield client


def _token(client: httpx.Client, *, tenant_id: str | None = None) -> str:
    return issue_token(client, tenant_id=tenant_id)["access_token"]


def test_chaos_redis_outage_readiness_and_recovery(client: httpx.Client) -> None:
    live = client.get("/health/live")
    assert live.status_code == 200
    ready = client.get("/health/ready")
    assert ready.status_code == 200

    stopped = _compose("stop", "redis")
    assert stopped.returncode == 0, stopped.stderr
    try:
        # Liveness remains OK; readiness degrades.
        assert client.get("/health/live").status_code == 200
        degraded = None
        for _ in range(20):
            response = client.get("/health/ready")
            if response.status_code == 503:
                degraded = response
                break
            time.sleep(0.5)
        assert degraded is not None
        assert degraded.json()["checks"]["redis"]["status"] == "down"
    finally:
        started = _compose("start", "redis")
        assert started.returncode == 0, started.stderr
        wait_ready(timeout=90)


def test_chaos_outbox_worker_restart_recovers(client: httpx.Client) -> None:
    token = _token(client)
    headers = {"Authorization": f"Bearer {token}"}
    wallet = client.post(
        "/v1/wallets",
        json={"currency": "USD"},
        headers=headers,
    )
    assert wallet.status_code == 201, wallet.text
    wallet_id = wallet.json()["id"]

    stopped = _compose("stop", "outbox-publisher")
    assert stopped.returncode == 0, stopped.stderr
    try:
        credit = client.post(
            "/v1/transactions/credits",
            json={
                "wallet_id": wallet_id,
                "actor_id": str(uuid.uuid4()),
                "amount_minor": 100,
            },
            headers={**headers, "Idempotency-Key": f"chaos-credit-{uuid.uuid4()}"},
        )
        assert credit.status_code == 201, credit.text
        # Financial commit succeeded even while publisher is down.
        got = client.get(f"/v1/wallets/{wallet_id}", headers=headers)
        assert got.status_code == 200
        assert got.json()["available_balance_minor"] == 100
    finally:
        started = _compose("start", "outbox-publisher")
        assert started.returncode == 0, started.stderr
        # Worker health file should reappear.
        deadline = time.time() + 60
        while time.time() < deadline:
            ps = _compose("ps", "outbox-publisher")
            if "healthy" in ps.stdout.lower() or "(healthy)" in ps.stdout:
                break
            time.sleep(2)
        assert client.get("/health/live").status_code == 200


def test_chaos_api_restart_preserves_balances(client: httpx.Client) -> None:
    issued = issue_token(client)
    token = issued["access_token"]
    tenant_id = issued["tenant_id"]
    headers = auth_headers(token)
    wallet = client.post(
        "/v1/wallets",
        json={"currency": "USD"},
        headers=headers,
    )
    wallet_id = wallet.json()["id"]
    credit = client.post(
        "/v1/transactions/credits",
        json={"wallet_id": wallet_id, "actor_id": tenant_id, "amount_minor": 250},
        headers={**headers, "Idempotency-Key": f"chaos-api-{uuid.uuid4()}"},
    )
    assert credit.status_code == 201

    restarted = _compose("restart", "api")
    assert restarted.returncode == 0, restarted.stderr
    wait_api_recovered(live_timeout=60, ready_timeout=90)

    token2 = _token(client, tenant_id=tenant_id)
    got = client.get(
        f"/v1/wallets/{wallet_id}",
        headers=auth_headers(token2),
    )
    assert got.status_code == 200
    assert got.json()["available_balance_minor"] == 250


def test_chaos_kafka_outage_then_recovery(client: httpx.Client) -> None:
    token = _token(client)
    headers = {"Authorization": f"Bearer {token}"}
    wallet = client.post(
        "/v1/wallets",
        json={"currency": "USD"},
        headers=headers,
    )
    assert wallet.status_code == 201
    wallet_id = wallet.json()["id"]

    stopped = _compose("stop", "redpanda")
    assert stopped.returncode == 0, stopped.stderr
    try:
        assert client.get("/health/live").status_code == 200
        degraded = None
        for _ in range(30):
            response = client.get("/health/ready")
            if response.status_code == 503:
                degraded = response
                break
            time.sleep(0.5)
        assert degraded is not None
        assert degraded.json()["checks"]["kafka"]["status"] == "down"

        credit = client.post(
            "/v1/transactions/credits",
            json={
                "wallet_id": wallet_id,
                "actor_id": str(uuid.uuid4()),
                "amount_minor": 75,
            },
            headers={**headers, "Idempotency-Key": f"chaos-kafka-{uuid.uuid4()}"},
        )
        # Ledger commit must succeed even when broker is down (outbox pending).
        assert credit.status_code == 201, credit.text
        got = client.get(f"/v1/wallets/{wallet_id}", headers=headers)
        assert got.json()["available_balance_minor"] == 75
    finally:
        started = _compose("start", "redpanda")
        assert started.returncode == 0, started.stderr
        wait_ready(timeout=120)


def test_chaos_full_stack_restart_persists_state(client: httpx.Client) -> None:
    issued = issue_token(client)
    tenant_id = issued["tenant_id"]
    headers = auth_headers(issued["access_token"])
    wallet = client.post(
        "/v1/wallets",
        json={"currency": "USD"},
        headers=headers,
    )
    wallet_id = wallet.json()["id"]
    credit = client.post(
        "/v1/transactions/credits",
        json={"wallet_id": wallet_id, "actor_id": tenant_id, "amount_minor": 333},
        headers={**headers, "Idempotency-Key": f"chaos-full-{uuid.uuid4()}"},
    )
    assert credit.status_code == 201

    restarted = _compose("restart")
    assert restarted.returncode == 0, restarted.stderr
    wait_api_recovered(live_timeout=120, ready_timeout=120)

    token2 = _token(client, tenant_id=tenant_id)
    got = client.get(
        f"/v1/wallets/{wallet_id}",
        headers=auth_headers(token2),
    )
    assert got.status_code == 200
    assert got.json()["available_balance_minor"] == 333


def test_chaos_postgres_outage_readiness_and_liveness(client: httpx.Client) -> None:
    assert client.get("/health/live").status_code == 200
    stopped = _compose("stop", "postgres")
    assert stopped.returncode == 0, stopped.stderr
    try:
        assert client.get("/health/live").status_code == 200
        degraded = None
        for _ in range(30):
            response = client.get("/health/ready")
            if response.status_code == 503:
                degraded = response
                break
            time.sleep(0.5)
        assert degraded is not None
        assert degraded.json()["checks"]["database"]["status"] == "down"
    finally:
        started = _compose("start", "postgres")
        assert started.returncode == 0, started.stderr
        wait_ready(timeout=120)


def test_chaos_redis_outage_fail_closed_mutations(client: httpx.Client) -> None:
    token = _token(client)
    headers = {"Authorization": f"Bearer {token}"}
    wallet = client.post(
        "/v1/wallets",
        json={"currency": "USD"},
        headers=headers,
    )
    assert wallet.status_code == 201
    wallet_id = wallet.json()["id"]

    stopped = _compose("stop", "redis")
    assert stopped.returncode == 0, stopped.stderr
    try:
        assert client.get("/health/live").status_code == 200
        # Wait until redis shows down
        for _ in range(20):
            ready = client.get("/health/ready")
            if ready.status_code == 503 and ready.json()["checks"]["redis"]["status"] == "down":
                break
            time.sleep(0.5)
        mutation = client.post(
            "/v1/transactions/credits",
            json={
                "wallet_id": wallet_id,
                "actor_id": str(uuid.uuid4()),
                "amount_minor": 10,
            },
            headers={**headers, "Idempotency-Key": f"chaos-rl-{uuid.uuid4()}"},
        )
        assert mutation.status_code == 503, mutation.text
        # Reads fail open under Redis outage policy.
        got = client.get(f"/v1/wallets/{wallet_id}", headers=headers)
        assert got.status_code in {200, 503}
        if got.status_code == 200:
            assert got.json()["available_balance_minor"] == 0
    finally:
        started = _compose("start", "redis")
        assert started.returncode == 0, started.stderr
        wait_ready(timeout=90)


def test_chaos_provider_timeout_no_partial_balance(client: httpx.Client) -> None:
    wait_ready(timeout=90)
    issued = issue_token(
        client,
        scopes=[
            "wallet:read",
            "wallet:write",
            "wallet:credit",
            "wallet:hold",
            "provider:write",
            "admin",
        ],
    )
    tenant_id = issued["tenant_id"]
    headers = auth_headers(issued["access_token"])
    wallet = client.post(
        "/v1/wallets",
        json={"currency": "USD"},
        headers=headers,
    )
    wallet_id = wallet.json()["id"]
    credit = client.post(
        "/v1/transactions/credits",
        json={"wallet_id": wallet_id, "actor_id": tenant_id, "amount_minor": 5_000},
        headers={**headers, "Idempotency-Key": f"chaos-to-credit-{uuid.uuid4()}"},
    )
    assert credit.status_code == 201
    before = client.get(f"/v1/wallets/{wallet_id}", headers=headers).json()
    try:
        timed = client.post(
            "/v1/payments",
            json={
                "wallet_id": wallet_id,
                "actor_id": tenant_id,
                "provider": "nexuspay",
                "amount_minor": 100,
                "currency": "USD",
                "reference": f"timeout-{uuid.uuid4().hex[:8]}",
                "metadata": {"scenario": "timeout"},
                "place_hold": True,
            },
            headers={**headers, "Idempotency-Key": f"chaos-timeout-{uuid.uuid4()}"},
            timeout=20.0,
        )
        assert timed.status_code in {400, 502, 503, 504, 500}, timed.text
    except httpx.ReadTimeout:
        # Upstream timed out before an HTTP status was returned — still no partial commit.
        pass
    after = client.get(f"/v1/wallets/{wallet_id}", headers=headers).json()
    assert after["available_balance_minor"] == before["available_balance_minor"]
    assert after["pending_balance_minor"] == before["pending_balance_minor"]


def test_chaos_idempotent_retry_after_api_restart(client: httpx.Client) -> None:
    issued = issue_token(client)
    tenant_id = issued["tenant_id"]
    headers = auth_headers(issued["access_token"])
    wallet = client.post(
        "/v1/wallets",
        json={"currency": "USD"},
        headers=headers,
    )
    wallet_id = wallet.json()["id"]
    key = f"chaos-idem-{uuid.uuid4()}"
    payload = {
        "wallet_id": wallet_id,
        "actor_id": tenant_id,
        "amount_minor": 40,
    }
    first = client.post(
        "/v1/transactions/credits",
        json=payload,
        headers={**headers, "Idempotency-Key": key},
    )
    assert first.status_code == 201
    entry_id = first.json()["id"]
    restarted = _compose("restart", "api")
    assert restarted.returncode == 0
    wait_api_recovered(live_timeout=60, ready_timeout=90)
    token2 = _token(client, tenant_id=tenant_id)
    headers2 = auth_headers(token2)
    second = client.post(
        "/v1/transactions/credits",
        json=payload,
        headers={**headers2, "Idempotency-Key": key},
    )
    assert second.status_code == 201, second.text
    assert second.json()["id"] == entry_id
    assert second.json().get("idempotent_replay") is True
    bal = client.get(f"/v1/wallets/{wallet_id}", headers=headers2).json()
    assert bal["available_balance_minor"] == 40


def test_chaos_api_restart_cycles_remain_deterministic(client: httpx.Client) -> None:
    """Repeated API restarts with bounded live→ready polling (no fixed sleeps)."""
    issued = issue_token(client)
    tenant_id = issued["tenant_id"]
    headers = auth_headers(issued["access_token"])
    wallet = client.post("/v1/wallets", json={"currency": "USD"}, headers=headers)
    assert wallet.status_code == 201, wallet.text
    wallet_id = wallet.json()["id"]
    credit = client.post(
        "/v1/transactions/credits",
        json={"wallet_id": wallet_id, "actor_id": tenant_id, "amount_minor": 500},
        headers={**headers, "Idempotency-Key": f"cycle-seed-{uuid.uuid4()}"},
    )
    assert credit.status_code == 201, credit.text
    key = f"cycle-idem-{uuid.uuid4()}"
    first = client.post(
        "/v1/transactions/credits",
        json={"wallet_id": wallet_id, "actor_id": tenant_id, "amount_minor": 7},
        headers={**headers, "Idempotency-Key": key},
    )
    assert first.status_code == 201
    entry_id = first.json()["id"]
    expected_balance = 507

    for cycle in range(5):
        restarted = _compose("restart", "api")
        assert restarted.returncode == 0, restarted.stderr
        ready = wait_api_recovered(live_timeout=60, ready_timeout=90)
        assert ready["status"] == "ok"
        for name in ("database", "redis", "kafka"):
            assert ready["checks"][name]["status"] == "up"

        token = _token(client, tenant_id=tenant_id)
        hdrs = auth_headers(token)
        live = client.get("/health/live")
        assert live.status_code == 200
        got = client.get(f"/v1/wallets/{wallet_id}", headers=hdrs)
        assert got.status_code == 200, f"cycle={cycle} {got.text}"
        assert got.json()["available_balance_minor"] == expected_balance

        replay = client.post(
            "/v1/transactions/credits",
            json={"wallet_id": wallet_id, "actor_id": tenant_id, "amount_minor": 7},
            headers={**hdrs, "Idempotency-Key": key},
        )
        assert replay.status_code == 201, f"cycle={cycle} {replay.text}"
        assert replay.json()["id"] == entry_id
        assert replay.json().get("idempotent_replay") is True
        assert (
            client.get(f"/v1/wallets/{wallet_id}", headers=hdrs).json()["available_balance_minor"]
            == expected_balance
        )
