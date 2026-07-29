"""DTOs for ledger use cases."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from stip.domain.ledger.entry import EntryStatus, EntryType, LedgerEntry


@dataclass(frozen=True, slots=True)
class PostTransactionCommand:
    wallet_id: UUID
    actor_id: UUID
    amount_minor: int
    idempotency_key: str
    correlation_id: UUID | None = None
    description: str | None = None
    related_transaction_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class TransactionResult:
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
    wallet_available_balance_minor: int | None
    wallet_pending_balance_minor: int | None
    idempotent_replay: bool = False

    @classmethod
    def from_entry(
        cls,
        entry: LedgerEntry,
        *,
        available_balance_minor: int | None = None,
        pending_balance_minor: int | None = None,
        idempotent_replay: bool = False,
    ) -> TransactionResult:
        return cls(
            id=entry.id,
            wallet_id=entry.wallet_id,
            entry_type=entry.entry_type,
            status=entry.status,
            amount_minor=entry.amount_minor,
            currency=entry.currency,
            actor_id=entry.actor_id,
            correlation_id=entry.correlation_id,
            related_entry_id=entry.related_entry_id,
            description=entry.description,
            created_at=entry.created_at,
            wallet_available_balance_minor=available_balance_minor,
            wallet_pending_balance_minor=pending_balance_minor,
            idempotent_replay=idempotent_replay,
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "wallet_id": str(self.wallet_id),
            "entry_type": self.entry_type.value,
            "status": self.status.value,
            "amount_minor": self.amount_minor,
            "currency": self.currency,
            "actor_id": str(self.actor_id),
            "correlation_id": str(self.correlation_id),
            "related_entry_id": (
                str(self.related_entry_id) if self.related_entry_id is not None else None
            ),
            "description": self.description,
            "created_at": self.created_at.isoformat(),
            "wallet_available_balance_minor": self.wallet_available_balance_minor,
            "wallet_pending_balance_minor": self.wallet_pending_balance_minor,
        }
