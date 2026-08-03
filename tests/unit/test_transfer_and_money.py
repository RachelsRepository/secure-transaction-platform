"""Transfer use-case and money bound tests."""

from uuid import uuid4

import pytest

from stip.application.ledger.transfer import TransferCommand, TransferFunds
from stip.domain.exceptions import InsufficientFundsError, ValidationError
from stip.domain.ledger.posting import LedgerPoster
from stip.domain.money import (
    MAX_SUPPORTED_AMOUNT_MINOR,
    ensure_bounded_positive_amount,
    ensure_sum_within_bounds,
)
from stip.domain.wallets.wallet import Wallet
from tests.fakes import ledger_stack


@pytest.mark.asyncio
async def test_transfer_moves_funds_atomically() -> None:
    wallets, ledger, idempotency, audits, outbox = ledger_stack()
    actor = uuid4()
    source = await wallets.add(
        LedgerPoster()
        .credit(Wallet.create(owner_id=uuid4(), currency="USD"), amount_minor=5000, actor_id=actor)
        .wallet
    )
    dest = await wallets.add(Wallet.create(owner_id=uuid4(), currency="USD"))
    result = await TransferFunds(
        wallets=wallets,
        ledger=ledger,
        idempotency=idempotency,
        audits=audits,
        outbox=outbox,
    ).execute(
        TransferCommand(
            source_wallet_id=source.id,
            destination_wallet_id=dest.id,
            actor_id=actor,
            amount_minor=1500,
            idempotency_key="xfer-1",
        )
    )
    assert result.debit.wallet_available_balance_minor == 3500
    assert result.credit.wallet_available_balance_minor == 1500
    replay = await TransferFunds(
        wallets=wallets,
        ledger=ledger,
        idempotency=idempotency,
        audits=audits,
        outbox=outbox,
    ).execute(
        TransferCommand(
            source_wallet_id=source.id,
            destination_wallet_id=dest.id,
            actor_id=actor,
            amount_minor=1500,
            idempotency_key="xfer-1",
        )
    )
    assert replay.debit.idempotent_replay is True


@pytest.mark.asyncio
async def test_transfer_insufficient_funds() -> None:
    wallets, ledger, idempotency, audits, outbox = ledger_stack()
    actor = uuid4()
    source = await wallets.add(Wallet.create(owner_id=uuid4(), currency="USD"))
    dest = await wallets.add(Wallet.create(owner_id=uuid4(), currency="USD"))
    with pytest.raises(InsufficientFundsError):
        await TransferFunds(
            wallets=wallets,
            ledger=ledger,
            idempotency=idempotency,
            audits=audits,
            outbox=outbox,
        ).execute(
            TransferCommand(
                source_wallet_id=source.id,
                destination_wallet_id=dest.id,
                actor_id=actor,
                amount_minor=1,
                idempotency_key="xfer-fail",
            )
        )


def test_amount_bounds() -> None:
    from stip.domain.money import MAX_AMOUNT_MINOR

    assert ensure_bounded_positive_amount(1) == 1
    assert ensure_bounded_positive_amount(MAX_SUPPORTED_AMOUNT_MINOR) == MAX_SUPPORTED_AMOUNT_MINOR
    with pytest.raises(ValidationError):
        ensure_bounded_positive_amount(0)
    with pytest.raises(ValidationError):
        ensure_bounded_positive_amount(MAX_SUPPORTED_AMOUNT_MINOR + 1)
    assert ensure_sum_within_bounds(1, 2, 3) == 6
    with pytest.raises(ValidationError):
        ensure_sum_within_bounds(MAX_AMOUNT_MINOR, 1)
