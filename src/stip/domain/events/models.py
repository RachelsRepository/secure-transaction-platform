"""Domain event definitions for the transactional outbox."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from stip.domain.ledger.entry import EntryType, LedgerEntry

# Wire format version for outbox/Kafka JSON envelopes. Bump when payload contracts change.
# Full compatibility matrix / dual-read is a future ADR (see docs/adr).
EVENT_SCHEMA_VERSION = 1


class DomainEventType(StrEnum):
    TRANSACTION_CREATED = "transaction.created"
    TRANSACTION_COMPLETED = "transaction.completed"
    REFUND_COMPLETED = "refund.completed"


@dataclass(frozen=True, slots=True)
class DomainEvent:
    """Business fact written to the transactional outbox (transport-agnostic)."""

    event_id: UUID
    event_type: DomainEventType
    aggregate_type: str
    aggregate_id: UUID
    occurred_at: datetime
    correlation_id: UUID
    causation_id: UUID | None
    payload: dict[str, Any]
    schema_version: int = EVENT_SCHEMA_VERSION

    def to_message(self) -> dict[str, Any]:
        """JSON-serializable envelope (ISO timestamps, string UUIDs)."""
        return {
            "schema_version": self.schema_version,
            "event_id": str(self.event_id),
            "event_type": self.event_type.value,
            "aggregate_type": self.aggregate_type,
            "aggregate_id": str(self.aggregate_id),
            "occurred_at": self.occurred_at.isoformat(),
            "correlation_id": str(self.correlation_id),
            "causation_id": str(self.causation_id) if self.causation_id else None,
            "payload": self.payload,
        }

    @classmethod
    def from_message(cls, message: dict[str, Any]) -> DomainEvent:
        causation = message.get("causation_id")
        version = int(message.get("schema_version") or EVENT_SCHEMA_VERSION)
        return cls(
            event_id=UUID(message["event_id"]),
            event_type=DomainEventType(message["event_type"]),
            aggregate_type=str(message["aggregate_type"]),
            aggregate_id=UUID(message["aggregate_id"]),
            occurred_at=datetime.fromisoformat(str(message["occurred_at"])),
            correlation_id=UUID(message["correlation_id"]),
            causation_id=UUID(causation) if causation else None,
            payload=dict(message.get("payload") or {}),
            schema_version=version,
        )


def _entry_payload(entry: LedgerEntry) -> dict[str, Any]:
    return {
        "transaction_id": str(entry.id),
        "wallet_id": str(entry.wallet_id),
        "entry_type": entry.entry_type.value,
        "status": entry.status.value,
        "amount_minor": entry.amount_minor,
        "currency": entry.currency,
        "actor_id": str(entry.actor_id),
        "related_entry_id": str(entry.related_entry_id) if entry.related_entry_id else None,
        "description": entry.description,
    }


def events_for_ledger_entry(entry: LedgerEntry) -> list[DomainEvent]:
    """Build outbox events for a newly posted ledger entry.

    Credits/debits/reversals emit Created + Completed.
    Refunds emit RefundCompleted.
    """
    now = entry.created_at if entry.created_at.tzinfo else entry.created_at.replace(tzinfo=UTC)
    payload = _entry_payload(entry)

    if entry.entry_type == EntryType.REFUND:
        return [
            DomainEvent(
                event_id=uuid4(),
                event_type=DomainEventType.REFUND_COMPLETED,
                aggregate_type="ledger_entry",
                aggregate_id=entry.id,
                occurred_at=now,
                correlation_id=entry.correlation_id,
                causation_id=entry.related_entry_id,
                payload=payload,
            )
        ]

    created = DomainEvent(
        event_id=uuid4(),
        event_type=DomainEventType.TRANSACTION_CREATED,
        aggregate_type="ledger_entry",
        aggregate_id=entry.id,
        occurred_at=now,
        correlation_id=entry.correlation_id,
        causation_id=entry.related_entry_id,
        payload=payload,
    )
    completed = DomainEvent(
        event_id=uuid4(),
        event_type=DomainEventType.TRANSACTION_COMPLETED,
        aggregate_type="ledger_entry",
        aggregate_id=entry.id,
        occurred_at=now,
        correlation_id=entry.correlation_id,
        causation_id=created.event_id,
        payload=payload,
    )
    return [created, completed]
