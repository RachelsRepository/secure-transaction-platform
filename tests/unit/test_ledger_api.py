"""HTTP API tests for transaction posting."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from stip.application.ledger.use_cases import (
    CreditWallet,
    DebitWallet,
    GetTransaction,
    ListWalletTransactions,
    RefundTransaction,
    ReverseTransaction,
)
from stip.domain.wallets.wallet import Wallet
from stip.infrastructure.config import Settings
from stip.infrastructure.dependencies import get_session
from stip.main import create_app
from tests.fakes import ledger_stack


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
    wallets, ledger, idempotency, audits, outbox = ledger_stack()

    async def seed_wallet() -> Wallet:
        wallet = Wallet.create(owner_id=uuid4(), currency="USD")
        return await wallets.add(wallet)

    wallet = await seed_wallet()

    def bind_credit(_session: Any) -> CreditWallet:
        return CreditWallet(
            wallets=wallets, ledger=ledger, idempotency=idempotency, audits=audits, outbox=outbox
        )

    def bind_debit(_session: Any) -> DebitWallet:
        return DebitWallet(
            wallets=wallets, ledger=ledger, idempotency=idempotency, audits=audits, outbox=outbox
        )

    def bind_refund(_session: Any) -> RefundTransaction:
        return RefundTransaction(
            wallets=wallets, ledger=ledger, idempotency=idempotency, audits=audits, outbox=outbox
        )

    def bind_reverse(_session: Any) -> ReverseTransaction:
        return ReverseTransaction(
            wallets=wallets, ledger=ledger, idempotency=idempotency, audits=audits, outbox=outbox
        )

    def bind_get(_session: Any) -> GetTransaction:
        return GetTransaction(ledger)

    def bind_list(_session: Any) -> ListWalletTransactions:
        return ListWalletTransactions(ledger)

    async def fake_session() -> AsyncIterator[object]:
        yield object()

    monkeypatch.setattr("stip.presentation.transactions.get_credit_wallet", bind_credit)
    monkeypatch.setattr("stip.presentation.transactions.get_debit_wallet", bind_debit)
    monkeypatch.setattr("stip.presentation.transactions.get_refund_transaction", bind_refund)
    monkeypatch.setattr("stip.presentation.transactions.get_reverse_transaction", bind_reverse)
    monkeypatch.setattr("stip.presentation.transactions.get_get_transaction", bind_get)
    monkeypatch.setattr(
        "stip.presentation.transactions.get_list_wallet_transactions",
        bind_list,
    )

    app = create_app(settings=_test_settings())
    app.dependency_overrides[get_session] = fake_session
    app.state.test_wallet_id = wallet.id
    app.state.test_actor_id = uuid4()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        client.test_wallet_id = wallet.id  # type: ignore[attr-defined]
        client.test_actor_id = app.state.test_actor_id  # type: ignore[attr-defined]
        yield client
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_transaction_http_flow(api_client: AsyncClient) -> None:
    wallet_id = str(api_client.test_wallet_id)  # type: ignore[attr-defined]
    actor_id = str(api_client.test_actor_id)  # type: ignore[attr-defined]
    body = {
        "wallet_id": wallet_id,
        "actor_id": actor_id,
        "amount_minor": 1000,
        "description": "funding",
    }

    credit = await api_client.post(
        "/v1/transactions/credits",
        json=body,
        headers={"Idempotency-Key": "http-credit-1"},
    )
    assert credit.status_code == 201
    assert credit.json()["wallet_available_balance_minor"] == 1000

    replay = await api_client.post(
        "/v1/transactions/credits",
        json=body,
        headers={"Idempotency-Key": "http-credit-1"},
    )
    assert replay.status_code == 201
    assert replay.json()["idempotent_replay"] is True
    assert replay.json()["id"] == credit.json()["id"]

    debit = await api_client.post(
        "/v1/transactions/debits",
        json={**body, "amount_minor": 300},
        headers={"Idempotency-Key": "http-debit-1"},
    )
    assert debit.status_code == 201
    debit_id = debit.json()["id"]

    refund = await api_client.post(
        "/v1/transactions/refunds",
        json={
            **body,
            "amount_minor": 100,
            "related_transaction_id": debit_id,
        },
        headers={"Idempotency-Key": "http-refund-1"},
    )
    assert refund.status_code == 201
    assert refund.json()["wallet_available_balance_minor"] == 800

    listed = await api_client.get(f"/v1/wallets/{wallet_id}/transactions")
    assert listed.status_code == 200
    assert listed.json()["count"] >= 3

    fetched = await api_client.get(f"/v1/transactions/{debit_id}")
    assert fetched.status_code == 200
    assert fetched.json()["entry_type"] == "debit"


@pytest.mark.asyncio
async def test_debit_insufficient_funds_http(api_client: AsyncClient) -> None:
    response = await api_client.post(
        "/v1/transactions/debits",
        json={
            "wallet_id": str(api_client.test_wallet_id),  # type: ignore[attr-defined]
            "actor_id": str(api_client.test_actor_id),  # type: ignore[attr-defined]
            "amount_minor": 5,
        },
        headers={"Idempotency-Key": "http-debit-fail"},
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_reverse_credit_http(api_client: AsyncClient) -> None:
    wallet_id = str(api_client.test_wallet_id)  # type: ignore[attr-defined]
    actor_id = str(api_client.test_actor_id)  # type: ignore[attr-defined]
    credit = await api_client.post(
        "/v1/transactions/credits",
        json={"wallet_id": wallet_id, "actor_id": actor_id, "amount_minor": 500},
        headers={"Idempotency-Key": "rev-credit"},
    )
    credit_id = credit.json()["id"]
    reversal = await api_client.post(
        "/v1/transactions/reversals",
        json={
            "wallet_id": wallet_id,
            "actor_id": actor_id,
            "amount_minor": 500,
            "related_transaction_id": credit_id,
        },
        headers={"Idempotency-Key": "rev-1"},
    )
    assert reversal.status_code == 201
    assert reversal.json()["entry_type"] == "reversal"
    assert reversal.json()["wallet_available_balance_minor"] == 0


@pytest.mark.asyncio
async def test_openapi_includes_transaction_paths(api_client: AsyncClient) -> None:
    response = await api_client.get("/openapi.json")
    paths = response.json()["paths"]
    assert "/v1/transactions/credits" in paths
    assert "/v1/transactions/debits" in paths
    assert "/v1/transactions/refunds" in paths
    assert "/v1/transactions/reversals" in paths
