"""Unit tests for wallet domain rules."""

from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from stip.domain.exceptions import ConflictError, ValidationError
from stip.domain.wallets.value_objects import (
    WalletStatus,
    ensure_non_negative_balance,
    normalize_currency,
)
from stip.domain.wallets.wallet import Wallet


def test_normalize_currency_accepts_iso_code() -> None:
    assert normalize_currency(" usd ") == "USD"


def test_normalize_currency_rejects_invalid_code() -> None:
    with pytest.raises(ValidationError):
        normalize_currency("US")


def test_create_wallet_starts_active_with_zero_balances() -> None:
    owner_id = uuid4()
    wallet = Wallet.create(owner_id=owner_id, currency="eur")
    assert wallet.owner_id == owner_id
    assert wallet.currency == "EUR"
    assert wallet.available_balance_minor == 0
    assert wallet.pending_balance_minor == 0
    assert wallet.status == WalletStatus.ACTIVE


def test_status_transition_active_to_frozen() -> None:
    wallet = Wallet.create(owner_id=uuid4(), currency="USD")
    frozen = wallet.transition_status(WalletStatus.FROZEN)
    assert frozen.status == WalletStatus.FROZEN
    assert frozen.updated_at >= wallet.updated_at


def test_cannot_reopen_closed_wallet() -> None:
    wallet = Wallet.create(owner_id=uuid4(), currency="USD")
    closed = wallet.transition_status(WalletStatus.CLOSED)
    with pytest.raises(ConflictError):
        closed.transition_status(WalletStatus.ACTIVE)


def test_cannot_close_wallet_with_balance() -> None:
    wallet = Wallet.create(owner_id=uuid4(), currency="USD")
    funded = wallet.with_balances(available_balance_minor=1, pending_balance_minor=0)
    with pytest.raises(ConflictError):
        funded.transition_status(WalletStatus.CLOSED)


def test_assert_deletable_requires_closed_and_zero_balances() -> None:
    wallet = Wallet.create(owner_id=uuid4(), currency="USD")
    with pytest.raises(ConflictError):
        wallet.assert_deletable()

    closed = wallet.transition_status(WalletStatus.CLOSED)
    closed.assert_deletable()


def test_with_balances_rejects_negative() -> None:
    wallet = Wallet.create(owner_id=uuid4(), currency="USD")
    with pytest.raises(ValidationError):
        wallet.with_balances(available_balance_minor=-1, pending_balance_minor=0)


def test_same_status_transition_is_noop() -> None:
    wallet = Wallet.create(owner_id=uuid4(), currency="USD")
    same = wallet.transition_status(WalletStatus.ACTIVE)
    assert same is wallet


def test_assert_deletable_rejects_non_zero_closed_wallet() -> None:
    wallet = Wallet.create(owner_id=uuid4(), currency="USD")
    funded = wallet.with_balances(available_balance_minor=5, pending_balance_minor=0)
    closed_funded = replace(funded, status=WalletStatus.CLOSED)
    with pytest.raises(ConflictError):
        closed_funded.assert_deletable()


def test_ensure_non_negative_balance_rejects_bool() -> None:
    with pytest.raises(ValidationError):
        ensure_non_negative_balance(True, field_name="available_balance_minor")


def test_with_balances_rejects_closed_wallet() -> None:
    wallet = Wallet.create(owner_id=uuid4(), currency="USD").transition_status(
        WalletStatus.CLOSED,
        now=datetime.now(UTC),
    )
    with pytest.raises(ConflictError):
        wallet.with_balances(available_balance_minor=1, pending_balance_minor=0)
