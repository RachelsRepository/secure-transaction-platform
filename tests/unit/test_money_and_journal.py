"""Unit tests for amount bounds and journal balancing."""

import pytest

from stip.domain.accounting.journal import (
    AccountType,
    JournalEntry,
    JournalPosting,
    LedgerAccount,
)
from stip.domain.exceptions import ValidationError
from stip.domain.money import MAX_SUPPORTED_AMOUNT_MINOR, ensure_bounded_positive_amount


def test_amount_rejects_above_supported_max() -> None:
    with pytest.raises(ValidationError, match="maximum supported"):
        ensure_bounded_positive_amount(MAX_SUPPORTED_AMOUNT_MINOR + 1)


def test_amount_accepts_supported_max() -> None:
    assert ensure_bounded_positive_amount(MAX_SUPPORTED_AMOUNT_MINOR) == MAX_SUPPORTED_AMOUNT_MINOR


def test_journal_must_balance() -> None:
    funding = LedgerAccount.create(
        code="system:funding_clearing",
        name="Funding",
        account_type=AccountType.ASSET,
        currency="USD",
    )
    wallet = LedgerAccount.create(
        code="wallet:x:available",
        name="Wallet",
        account_type=AccountType.LIABILITY,
        currency="USD",
    )
    with pytest.raises(ValidationError, match="unbalanced"):
        JournalEntry.create(
            transaction_id=funding.id,
            reference="bad",
            currency="USD",
            postings=[
                JournalPosting.debit(account=funding, amount_minor=100),
                JournalPosting.credit(account=wallet, amount_minor=50),
            ],
        )


def test_journal_balances() -> None:
    funding = LedgerAccount.create(
        code="system:funding_clearing",
        name="Funding",
        account_type=AccountType.ASSET,
        currency="USD",
    )
    wallet = LedgerAccount.create(
        code="wallet:x:available",
        name="Wallet",
        account_type=AccountType.LIABILITY,
        currency="USD",
    )
    journal = JournalEntry.create(
        transaction_id=funding.id,
        reference="wallet.credit",
        currency="USD",
        postings=[
            JournalPosting.debit(account=funding, amount_minor=100),
            JournalPosting.credit(account=wallet, amount_minor=100),
        ],
    )
    assert journal.total_minor == 100
