# ruff: noqa: S108,S608
"""Deterministic publish/ack ambiguity: crash after Kafka ack before PUBLISHED.

Arms a one-shot sentinel in the outbox publisher container so the worker exits
after a real broker acknowledgment and before marking the outbox row published.
Compose restarts the worker; the row is republished; consumers remain idempotent;
financial effects stay exactly once.
"""

from __future__ import annotations

import time
import uuid

import httpx
import pytest

from tests.support.compose_wait import (
    BASE_URL,
    NO_KEEPALIVE,
    wait_live,
)
from tests.support.compose_wait import (
    compose as _compose,
)
from tests.support.http_auth import auth_headers, issue_token

pytestmark = pytest.mark.chaos

CRASH_SENTINEL = "/tmp/stip-outbox-crash-after-ack"


def _psql(sql: str) -> str:
    result = _compose(
        "exec",
        "-T",
        "postgres",
        "psql",
        "-U",
        "stip",
        "-d",
        "stip",
        "-v",
        "ON_ERROR_STOP=1",
        "-t",
        "-A",
        "-c",
        sql,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    return result.stdout.strip()


@pytest.fixture(scope="module")
def client() -> httpx.Client:
    try:
        wait_live(timeout=30)
    except AssertionError as exc:
        pytest.skip(f"API not available: {exc}")
    with httpx.Client(base_url=BASE_URL, timeout=30.0, limits=NO_KEEPALIVE) as client:
        yield client


def test_publish_ack_crash_replays_without_duplicate_financial_effect(
    client: httpx.Client,
) -> None:
    issued = issue_token(client)
    headers = auth_headers(issued["access_token"])
    tenant_id = issued["tenant_id"]

    wallet = client.post(
        "/v1/wallets",
        json={"currency": "USD"},
        headers=headers,
    )
    assert wallet.status_code == 201, wallet.text
    wallet_id = wallet.json()["id"]
    assert wallet.json()["owner_id"] == tenant_id

    # Arm one-shot crash: after Kafka ack, before outbox mark published.
    armed = _compose(
        "exec",
        "-T",
        "outbox-publisher",
        "sh",
        "-c",
        f"touch {CRASH_SENTINEL}",
    )
    assert armed.returncode == 0, armed.stderr

    idem = f"ack-crash-{uuid.uuid4()}"
    credit = client.post(
        "/v1/transactions/credits",
        json={
            "wallet_id": wallet_id,
            "actor_id": tenant_id,
            "amount_minor": 777,
        },
        headers={**headers, "Idempotency-Key": idem},
    )
    assert credit.status_code == 201, credit.text
    tx_id = credit.json()["id"]
    assert credit.json()["wallet_available_balance_minor"] == 777

    # Wait for publisher to republish and mark PUBLISHED (after auto-restart).
    deadline = time.time() + 120
    published = False
    while time.time() < deadline:
        unpublished = _psql("SELECT COUNT(*) FROM outbox_messages WHERE published_at IS NULL")
        if unpublished == "0":
            published = True
            break
        time.sleep(2.0)
    assert published, "outbox rows never reached PUBLISHED after crash recovery"

    # Financial effect exactly once.
    got = client.get(f"/v1/wallets/{wallet_id}", headers=headers)
    assert got.status_code == 200
    assert got.json()["available_balance_minor"] == 777

    journal_count = _psql(f"SELECT COUNT(*) FROM journals WHERE transaction_id = '{tx_id}'")
    assert journal_count == "1"

    posting_count = _psql(
        "SELECT COUNT(*) FROM journal_postings jp "
        "JOIN journals j ON j.id = jp.journal_id "
        f"WHERE j.transaction_id = '{tx_id}'"
    )
    assert posting_count == "2"  # balanced debit+credit

    # Consumer idempotency unique constraint holds.
    duplicates = _psql(
        "SELECT COUNT(*) FROM ("
        "  SELECT consumer_name, event_id, COUNT(*) AS c "
        "  FROM consumer_processed_events "
        "  GROUP BY consumer_name, event_id "
        "  HAVING COUNT(*) > 1"
        ") d"
    )
    assert duplicates == "0"

    processed = _psql(
        f"SELECT COUNT(*) FROM consumer_processed_events WHERE aggregate_id = '{tx_id}'"
    )
    assert int(processed) >= 1

    # Balance unchanged on idempotent credit replay.
    replay = client.post(
        "/v1/transactions/credits",
        json={
            "wallet_id": wallet_id,
            "actor_id": tenant_id,
            "amount_minor": 777,
        },
        headers={**headers, "Idempotency-Key": idem},
    )
    assert replay.status_code == 201
    assert replay.json()["idempotent_replay"] is True
    assert (
        client.get(f"/v1/wallets/{wallet_id}", headers=headers).json()["available_balance_minor"]
        == 777
    )

    # Ensure publisher is healthy again.
    wait_live(timeout=60)
