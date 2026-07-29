"""Ledger entry aggregate and enums."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from stip.domain.exceptions import ValidationError
from stip.domain.wallets.value_objects import normalize_currency


class EntryType(StrEnum):
    CREDIT = "credit"
    DEBIT = "debit"
    REFUND = "refund"
    REVERSAL = "reversal"


class EntryStatus(StrEnum):
    POSTED = "posted"
    REVERSED = "reversed"


def ensure_positive_amount(amount_minor: int) -> int:
    if not isinstance(amount_minor, int) or isinstance(amount_minor, bool):
        msg = "amount_minor must be an integer"
        raise ValidationError(msg)
    if amount_minor <= 0:
        msg = "amount_minor must be greater than 0"
        raise ValidationError(msg)
    return amount_minor


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    """Immutable posted ledger entry (append-only; status may move to reversed)."""

    id: UUID
    wallet_id: UUID
    entry_type: EntryType
    status: EntryStatus
    amount_minor: int
    currency: str
    actor_id: UUID
    correlation_id: UUID
    related_entry_id: UUID | None
    description: str | None
    created_at: datetime

    @classmethod
    def create(
        cls,
        *,
        wallet_id: UUID,
        entry_type: EntryType,
        amount_minor: int,
        currency: str,
        actor_id: UUID,
        correlation_id: UUID | None = None,
        related_entry_id: UUID | None = None,
        description: str | None = None,
        entry_id: UUID | None = None,
        now: datetime | None = None,
    ) -> LedgerEntry:
        if entry_type in {EntryType.REFUND, EntryType.REVERSAL} and related_entry_id is None:
            msg = f"{entry_type} requires related_entry_id"
            raise ValidationError(msg)
        if entry_type in {EntryType.CREDIT, EntryType.DEBIT} and related_entry_id is not None:
            msg = f"{entry_type} must not include related_entry_id"
            raise ValidationError(msg)

        normalized_description = description.strip() if description else None
        if normalized_description == "":
            normalized_description = None

        return cls(
            id=entry_id or uuid4(),
            wallet_id=wallet_id,
            entry_type=entry_type,
            status=EntryStatus.POSTED,
            amount_minor=ensure_positive_amount(amount_minor),
            currency=normalize_currency(currency),
            actor_id=actor_id,
            correlation_id=correlation_id or uuid4(),
            related_entry_id=related_entry_id,
            description=normalized_description,
            created_at=now or datetime.now(UTC),
        )

    def mark_reversed(self) -> LedgerEntry:
        if self.status == EntryStatus.REVERSED:
            return self
        if self.entry_type not in {EntryType.CREDIT, EntryType.DEBIT}:
            msg = "only credit or debit entries can be marked reversed"
            raise ValidationError(msg)
        return replace(self, status=EntryStatus.REVERSED)

    def __post_init__(self) -> None:
        object.__setattr__(self, "currency", normalize_currency(self.currency))
        object.__setattr__(self, "amount_minor", ensure_positive_amount(self.amount_minor))
