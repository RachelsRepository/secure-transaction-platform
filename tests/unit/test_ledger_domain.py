"""Unit tests for ledger posting domain rules."""

from uuid import uuid4

import pytest

from stip.domain.exceptions import ConflictError, InsufficientFundsError, ValidationError
from stip.domain.ledger.entry import EntryType
from stip.domain.ledger.posting import LedgerPoster
from stip.domain.wallets.value_objects import WalletStatus
from stip.domain.wallets.wallet import Wallet


@pytest.fixture
def poster() -> LedgerPoster:
    return LedgerPoster()


@pytest.fixture
def wallet() -> Wallet:
    return Wallet.create(owner_id=uuid4(), currency="USD")


def test_credit_increases_available(poster: LedgerPoster, wallet: Wallet) -> None:
    result = poster.credit(wallet, amount_minor=1000, actor_id=uuid4())
    assert result.entry.entry_type == EntryType.CREDIT
    assert result.wallet.available_balance_minor == 1000


def test_debit_decreases_available(poster: LedgerPoster, wallet: Wallet) -> None:
    funded = poster.credit(wallet, amount_minor=1000, actor_id=uuid4()).wallet
    result = poster.debit(funded, amount_minor=400, actor_id=uuid4())
    assert result.wallet.available_balance_minor == 600


def test_debit_insufficient_funds(poster: LedgerPoster, wallet: Wallet) -> None:
    with pytest.raises(InsufficientFundsError):
        poster.debit(wallet, amount_minor=1, actor_id=uuid4())


def test_frozen_wallet_cannot_post(poster: LedgerPoster, wallet: Wallet) -> None:
    frozen = wallet.transition_status(WalletStatus.FROZEN)
    with pytest.raises(ConflictError):
        poster.credit(frozen, amount_minor=100, actor_id=uuid4())


def test_refund_partial_and_full(poster: LedgerPoster, wallet: Wallet) -> None:
    actor = uuid4()
    funded = poster.credit(wallet, amount_minor=1000, actor_id=actor).wallet
    debit = poster.debit(funded, amount_minor=500, actor_id=actor)
    partial = poster.refund(
        debit.wallet,
        original=debit.entry,
        amount_minor=200,
        already_refunded_minor=0,
        actor_id=actor,
    )
    assert partial.wallet.available_balance_minor == 700
    with pytest.raises(ConflictError):
        poster.refund(
            partial.wallet,
            original=debit.entry,
            amount_minor=400,
            already_refunded_minor=200,
            actor_id=actor,
        )


def test_refund_requires_debit(poster: LedgerPoster, wallet: Wallet) -> None:
    credit = poster.credit(wallet, amount_minor=100, actor_id=uuid4())
    with pytest.raises(ValidationError):
        poster.refund(
            credit.wallet,
            original=credit.entry,
            amount_minor=50,
            already_refunded_minor=0,
            actor_id=uuid4(),
        )


def test_reversal_of_debit(poster: LedgerPoster, wallet: Wallet) -> None:
    actor = uuid4()
    funded = poster.credit(wallet, amount_minor=500, actor_id=actor).wallet
    debit = poster.debit(funded, amount_minor=200, actor_id=actor)
    reversal = poster.reverse(
        debit.wallet,
        original=debit.entry,
        already_refunded_minor=0,
        has_existing_reversal=False,
        actor_id=actor,
    )
    assert reversal.wallet.available_balance_minor == 500
    assert reversal.original_entry is not None
    assert reversal.original_entry.status.value == "reversed"


def test_cannot_reverse_after_refund(poster: LedgerPoster, wallet: Wallet) -> None:
    actor = uuid4()
    funded = poster.credit(wallet, amount_minor=500, actor_id=actor).wallet
    debit = poster.debit(funded, amount_minor=200, actor_id=actor)
    with pytest.raises(ConflictError):
        poster.reverse(
            debit.wallet,
            original=debit.entry,
            already_refunded_minor=50,
            has_existing_reversal=False,
            actor_id=actor,
        )
