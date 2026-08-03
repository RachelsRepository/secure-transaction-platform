"""Double-entry journal and chart-of-accounts domain types."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from stip.domain.exceptions import ValidationError
from stip.domain.money import ensure_bounded_positive_amount
from stip.domain.wallets.value_objects import normalize_currency


class AccountType(StrEnum):
    ASSET = "asset"
    LIABILITY = "liability"
    EQUITY = "equity"
    REVENUE = "revenue"
    EXPENSE = "expense"


class SystemAccountCode(StrEnum):
    FUNDING_CLEARING = "system:funding_clearing"
    PROVIDER_SETTLEMENT = "system:provider_settlement"
    FEE_REVENUE = "system:fee_revenue"


def wallet_available_code(wallet_id: UUID) -> str:
    return f"wallet:{wallet_id}:available"


def wallet_held_code(wallet_id: UUID) -> str:
    return f"wallet:{wallet_id}:held"


@dataclass(frozen=True, slots=True)
class LedgerAccount:
    id: UUID
    code: str
    name: str
    account_type: AccountType
    currency: str
    wallet_id: UUID | None
    created_at: datetime

    @classmethod
    def create(
        cls,
        *,
        code: str,
        name: str,
        account_type: AccountType,
        currency: str,
        wallet_id: UUID | None = None,
        account_id: UUID | None = None,
        now: datetime | None = None,
    ) -> LedgerAccount:
        return cls(
            id=account_id or uuid4(),
            code=code,
            name=name,
            account_type=account_type,
            currency=normalize_currency(currency),
            wallet_id=wallet_id,
            created_at=now or datetime.now(UTC),
        )


@dataclass(frozen=True, slots=True)
class JournalPosting:
    id: UUID
    account_id: UUID
    account_code: str
    direction: str  # "debit" | "credit"
    amount_minor: int
    currency: str

    @classmethod
    def debit(
        cls,
        *,
        account: LedgerAccount,
        amount_minor: int,
        posting_id: UUID | None = None,
    ) -> JournalPosting:
        return cls(
            id=posting_id or uuid4(),
            account_id=account.id,
            account_code=account.code,
            direction="debit",
            amount_minor=ensure_bounded_positive_amount(amount_minor),
            currency=account.currency,
        )

    @classmethod
    def credit(
        cls,
        *,
        account: LedgerAccount,
        amount_minor: int,
        posting_id: UUID | None = None,
    ) -> JournalPosting:
        return cls(
            id=posting_id or uuid4(),
            account_id=account.id,
            account_code=account.code,
            direction="credit",
            amount_minor=ensure_bounded_positive_amount(amount_minor),
            currency=account.currency,
        )


@dataclass(frozen=True, slots=True)
class JournalEntry:
    """Immutable balanced journal (sum debits == sum credits)."""

    id: UUID
    transaction_id: UUID
    reference: str
    currency: str
    description: str | None
    postings: tuple[JournalPosting, ...]
    effective_at: datetime
    created_at: datetime

    @classmethod
    def create(
        cls,
        *,
        transaction_id: UUID,
        reference: str,
        currency: str,
        postings: list[JournalPosting],
        description: str | None = None,
        journal_id: UUID | None = None,
        effective_at: datetime | None = None,
        now: datetime | None = None,
    ) -> JournalEntry:
        if len(postings) < 2:
            msg = "journal requires at least two postings"
            raise ValidationError(msg)
        normalized = normalize_currency(currency)
        debit_total = 0
        credit_total = 0
        for posting in postings:
            if posting.currency != normalized:
                msg = "all postings must share the journal currency"
                raise ValidationError(msg)
            if posting.direction == "debit":
                debit_total += posting.amount_minor
            elif posting.direction == "credit":
                credit_total += posting.amount_minor
            else:
                msg = f"invalid posting direction: {posting.direction}"
                raise ValidationError(msg)
        if debit_total != credit_total:
            msg = f"unbalanced journal: debits={debit_total} credits={credit_total}"
            raise ValidationError(msg)
        if debit_total <= 0:
            msg = "journal totals must be positive"
            raise ValidationError(msg)
        created = now or datetime.now(UTC)
        return cls(
            id=journal_id or uuid4(),
            transaction_id=transaction_id,
            reference=reference,
            currency=normalized,
            description=description,
            postings=tuple(postings),
            effective_at=effective_at or created,
            created_at=created,
        )

    @property
    def total_minor(self) -> int:
        return sum(p.amount_minor for p in self.postings if p.direction == "debit")
