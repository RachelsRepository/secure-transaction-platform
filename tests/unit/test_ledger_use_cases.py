"""Unit tests for ledger use cases including idempotency."""

from uuid import uuid4

import pytest

from stip.application.ledger.dto import PostTransactionCommand
from stip.application.ledger.use_cases import (
    CreditWallet,
    DebitWallet,
    GetTransaction,
    RefundTransaction,
    ReverseTransaction,
)
from stip.domain.exceptions import ConflictError, InsufficientFundsError, NotFoundError
from stip.domain.ledger.entry import EntryStatus
from stip.domain.wallets.wallet import Wallet
from tests.fakes import ledger_stack


@pytest.fixture
def stack():
    return ledger_stack()


async def _seed_wallet(wallets) -> Wallet:
    wallet = Wallet.create(owner_id=uuid4(), currency="USD")
    return await wallets.add(wallet)


@pytest.mark.asyncio
async def test_credit_debit_refund_flow(stack) -> None:
    wallets, ledger, idempotency, audits, outbox = stack
    wallet = await _seed_wallet(wallets)
    actor = uuid4()

    credit = await CreditWallet(
        wallets=wallets, ledger=ledger, idempotency=idempotency, audits=audits, outbox=outbox
    ).execute(
        PostTransactionCommand(
            wallet_id=wallet.id,
            actor_id=actor,
            amount_minor=1000,
            idempotency_key="credit-1",
        )
    )
    assert credit.wallet_available_balance_minor == 1000
    assert len(audits.items) == 1

    debit = await DebitWallet(
        wallets=wallets, ledger=ledger, idempotency=idempotency, audits=audits, outbox=outbox
    ).execute(
        PostTransactionCommand(
            wallet_id=wallet.id,
            actor_id=actor,
            amount_minor=400,
            idempotency_key="debit-1",
        )
    )
    assert debit.wallet_available_balance_minor == 600

    refund = await RefundTransaction(
        wallets=wallets, ledger=ledger, idempotency=idempotency, audits=audits, outbox=outbox
    ).execute(
        PostTransactionCommand(
            wallet_id=wallet.id,
            actor_id=actor,
            amount_minor=100,
            idempotency_key="refund-1",
            related_transaction_id=debit.id,
        )
    )
    assert refund.wallet_available_balance_minor == 700
    assert refund.entry_type.value == "refund"
    assert len(outbox.messages) >= 3  # credit created+completed, debit created+completed, refund
    types = {message.event.event_type.value for message in outbox.messages}
    assert "transaction.created" in types
    assert "transaction.completed" in types
    assert "refund.completed" in types


@pytest.mark.asyncio
async def test_reverse_debit_restores_balance(stack) -> None:
    wallets, ledger, idempotency, audits, outbox = stack
    wallet = await _seed_wallet(wallets)
    actor = uuid4()
    credit_uc = CreditWallet(
        wallets=wallets, ledger=ledger, idempotency=idempotency, audits=audits, outbox=outbox
    )
    debit_uc = DebitWallet(
        wallets=wallets, ledger=ledger, idempotency=idempotency, audits=audits, outbox=outbox
    )
    reverse_uc = ReverseTransaction(
        wallets=wallets, ledger=ledger, idempotency=idempotency, audits=audits, outbox=outbox
    )

    await credit_uc.execute(
        PostTransactionCommand(
            wallet_id=wallet.id,
            actor_id=actor,
            amount_minor=500,
            idempotency_key="c1",
        )
    )
    debit = await debit_uc.execute(
        PostTransactionCommand(
            wallet_id=wallet.id,
            actor_id=actor,
            amount_minor=200,
            idempotency_key="d1",
        )
    )
    reversal = await reverse_uc.execute(
        PostTransactionCommand(
            wallet_id=wallet.id,
            actor_id=actor,
            amount_minor=200,
            idempotency_key="r1",
            related_transaction_id=debit.id,
        )
    )
    assert reversal.wallet_available_balance_minor == 500
    original = await GetTransaction(ledger).execute(debit.id)
    assert original.status == EntryStatus.REVERSED


@pytest.mark.asyncio
async def test_idempotent_replay_returns_same_transaction(stack) -> None:
    wallets, ledger, idempotency, audits, outbox = stack
    wallet = await _seed_wallet(wallets)
    actor = uuid4()
    use_case = CreditWallet(
        wallets=wallets, ledger=ledger, idempotency=idempotency, audits=audits, outbox=outbox
    )
    command = PostTransactionCommand(
        wallet_id=wallet.id,
        actor_id=actor,
        amount_minor=250,
        idempotency_key="same-key",
    )
    first = await use_case.execute(command)
    second = await use_case.execute(command)
    assert second.idempotent_replay is True
    assert second.id == first.id
    assert len(ledger._items) == 1
    assert len(audits.items) == 1


@pytest.mark.asyncio
async def test_idempotency_key_conflict_on_payload_change(stack) -> None:
    wallets, ledger, idempotency, audits, outbox = stack
    wallet = await _seed_wallet(wallets)
    actor = uuid4()
    use_case = CreditWallet(
        wallets=wallets, ledger=ledger, idempotency=idempotency, audits=audits, outbox=outbox
    )
    await use_case.execute(
        PostTransactionCommand(
            wallet_id=wallet.id,
            actor_id=actor,
            amount_minor=250,
            idempotency_key="same-key",
        )
    )
    with pytest.raises(ConflictError):
        await use_case.execute(
            PostTransactionCommand(
                wallet_id=wallet.id,
                actor_id=actor,
                amount_minor=999,
                idempotency_key="same-key",
            )
        )


@pytest.mark.asyncio
async def test_debit_insufficient_funds(stack) -> None:
    wallets, ledger, idempotency, audits, outbox = stack
    wallet = await _seed_wallet(wallets)
    with pytest.raises(InsufficientFundsError):
        await DebitWallet(
            wallets=wallets, ledger=ledger, idempotency=idempotency, audits=audits, outbox=outbox
        ).execute(
            PostTransactionCommand(
                wallet_id=wallet.id,
                actor_id=uuid4(),
                amount_minor=1,
                idempotency_key="debit-fail",
            )
        )


@pytest.mark.asyncio
async def test_get_missing_transaction(stack) -> None:
    _, ledger, _, _, _ = stack
    with pytest.raises(NotFoundError):
        await GetTransaction(ledger).execute(uuid4())
