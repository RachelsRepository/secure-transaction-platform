"""Unit tests for hold domain and poster hold methods."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from stip.domain.exceptions import ConflictError, InsufficientFundsError
from stip.domain.holds.hold import HoldStatus, WalletHold
from stip.domain.ledger.posting import LedgerPoster
from stip.domain.wallets.wallet import Wallet


def test_hold_partial_capture_and_release() -> None:
    hold = WalletHold.create(
        wallet_id=uuid4(),
        amount_minor=1000,
        currency="USD",
        actor_id=uuid4(),
    )
    hold = hold.capture(400)
    assert hold.remaining_minor == 600
    assert hold.status == HoldStatus.ACTIVE
    hold = hold.release(600)
    assert hold.remaining_minor == 0
    assert hold.status == HoldStatus.RELEASED


def test_hold_rejects_over_capture() -> None:
    hold = WalletHold.create(
        wallet_id=uuid4(),
        amount_minor=100,
        currency="USD",
        actor_id=uuid4(),
    )
    with pytest.raises(ConflictError):
        hold.capture(101)


def test_expired_hold_cannot_capture() -> None:
    hold = WalletHold.create(
        wallet_id=uuid4(),
        amount_minor=100,
        currency="USD",
        actor_id=uuid4(),
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    with pytest.raises(ConflictError, match="expired"):
        hold.capture(50)


def test_poster_hold_capture_release_balances() -> None:
    poster = LedgerPoster()
    wallet = Wallet.create(owner_id=uuid4(), currency="USD")
    wallet = poster.credit(wallet, amount_minor=5000, actor_id=uuid4()).wallet
    held = poster.place_hold(wallet, amount_minor=2000)
    assert held.available_balance_minor == 3000
    assert held.pending_balance_minor == 2000
    captured = poster.capture_hold(held, amount_minor=500)
    assert captured.available_balance_minor == 3000
    assert captured.pending_balance_minor == 1500
    released = poster.release_hold(captured, amount_minor=1500)
    assert released.available_balance_minor == 4500
    assert released.pending_balance_minor == 0


def test_poster_hold_insufficient_funds() -> None:
    poster = LedgerPoster()
    wallet = Wallet.create(owner_id=uuid4(), currency="USD")
    with pytest.raises(InsufficientFundsError):
        poster.place_hold(wallet, amount_minor=1)
