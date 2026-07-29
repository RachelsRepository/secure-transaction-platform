"""In-memory fakes for unit tests."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from stip.application.ledger.ports import IdempotencyRecord
from stip.application.messaging.ports import OutboxMessage
from stip.domain.audit.audit_log import AuditLog
from stip.domain.events.models import DomainEvent
from stip.domain.ledger.entry import EntryType, LedgerEntry
from stip.domain.wallets.wallet import Wallet


class InMemoryWalletRepository:
    """Simple dict-backed WalletRepository for unit tests."""

    def __init__(self) -> None:
        self._items: dict[UUID, Wallet] = {}

    async def add(self, wallet: Wallet) -> Wallet:
        self._items[wallet.id] = wallet
        return wallet

    async def get_by_id(self, wallet_id: UUID) -> Wallet | None:
        return self._items.get(wallet_id)

    async def get_by_id_for_update(self, wallet_id: UUID) -> Wallet | None:
        return self._items.get(wallet_id)

    async def list_by_owner(self, owner_id: UUID) -> list[Wallet]:
        owned = [wallet for wallet in self._items.values() if wallet.owner_id == owner_id]
        return sorted(owned, key=lambda wallet: wallet.created_at, reverse=True)

    async def save(self, wallet: Wallet) -> Wallet:
        self._items[wallet.id] = wallet
        return wallet

    async def delete(self, wallet_id: UUID) -> None:
        del self._items[wallet_id]


class InMemoryLedgerRepository:
    def __init__(self) -> None:
        self._items: dict[UUID, LedgerEntry] = {}

    async def add(self, entry: LedgerEntry) -> LedgerEntry:
        self._items[entry.id] = entry
        return entry

    async def get_by_id(self, entry_id: UUID) -> LedgerEntry | None:
        return self._items.get(entry_id)

    async def save(self, entry: LedgerEntry) -> LedgerEntry:
        self._items[entry.id] = entry
        return entry

    async def sum_refunds_for(self, entry_id: UUID) -> int:
        return sum(
            entry.amount_minor
            for entry in self._items.values()
            if entry.related_entry_id == entry_id and entry.entry_type == EntryType.REFUND
        )

    async def has_reversal_for(self, entry_id: UUID) -> bool:
        return any(
            entry.related_entry_id == entry_id and entry.entry_type == EntryType.REVERSAL
            for entry in self._items.values()
        )

    async def list_by_wallet(self, wallet_id: UUID, *, limit: int = 100) -> list[LedgerEntry]:
        entries = [entry for entry in self._items.values() if entry.wallet_id == wallet_id]
        entries.sort(key=lambda entry: entry.created_at, reverse=True)
        return entries[:limit]


class InMemoryIdempotencyRepository:
    def __init__(self) -> None:
        self._items: dict[tuple[UUID, str], IdempotencyRecord] = {}

    async def get(self, *, actor_id: UUID, idempotency_key: str) -> IdempotencyRecord | None:
        return self._items.get((actor_id, idempotency_key))

    async def create(self, record: IdempotencyRecord) -> IdempotencyRecord:
        self._items[(record.actor_id, record.idempotency_key)] = record
        return record


class InMemoryAuditRepository:
    def __init__(self) -> None:
        self.items: list[AuditLog] = []

    async def add(self, audit: AuditLog) -> AuditLog:
        self.items.append(audit)
        return audit


class InMemoryOutboxRepository:
    def __init__(self) -> None:
        self.messages: list[OutboxMessage] = []

    async def add(self, event: DomainEvent) -> OutboxMessage:
        message = OutboxMessage(
            id=event.event_id,
            event=event,
            created_at=datetime.now(UTC),
            published_at=None,
            publish_attempts=0,
            last_error=None,
        )
        self.messages.append(message)
        return message

    async def add_many(self, events: list[DomainEvent]) -> list[OutboxMessage]:
        return [await self.add(event) for event in events]

    async def list_unpublished(self, *, limit: int = 100) -> list[OutboxMessage]:
        unpublished = [message for message in self.messages if message.published_at is None]
        return unpublished[:limit]

    async def mark_published(self, message_id: UUID, *, published_at: datetime) -> None:
        self.messages = [
            OutboxMessage(
                id=message.id,
                event=message.event,
                created_at=message.created_at,
                published_at=published_at if message.id == message_id else message.published_at,
                publish_attempts=message.publish_attempts,
                last_error=None if message.id == message_id else message.last_error,
            )
            for message in self.messages
        ]

    async def mark_publish_failure(self, message_id: UUID, *, error: str) -> None:
        updated: list[OutboxMessage] = []
        for message in self.messages:
            if message.id == message_id:
                updated.append(
                    OutboxMessage(
                        id=message.id,
                        event=message.event,
                        created_at=message.created_at,
                        published_at=message.published_at,
                        publish_attempts=message.publish_attempts + 1,
                        last_error=error,
                    )
                )
            else:
                updated.append(message)
        self.messages = updated


def ledger_stack() -> tuple[
    InMemoryWalletRepository,
    InMemoryLedgerRepository,
    InMemoryIdempotencyRepository,
    InMemoryAuditRepository,
    InMemoryOutboxRepository,
]:
    return (
        InMemoryWalletRepository(),
        InMemoryLedgerRepository(),
        InMemoryIdempotencyRepository(),
        InMemoryAuditRepository(),
        InMemoryOutboxRepository(),
    )


@dataclass
class InMemoryProjection:
    """Test sink that records consumer-side side effects."""

    notifications: list[dict[str, Any]] = field(default_factory=list)
    analytics: list[dict[str, Any]] = field(default_factory=list)
    reconciliation: list[dict[str, Any]] = field(default_factory=list)

    async def record_notification(self, record: dict[str, Any]) -> None:
        self.notifications.append(record)

    async def record_analytics(self, record: dict[str, Any]) -> None:
        self.analytics.append(record)

    async def record_reconciliation(self, record: dict[str, Any]) -> None:
        self.reconciliation.append(record)


class InMemoryEventPublisher:
    """Test double that records published events and DLQ envelopes."""

    def __init__(self) -> None:
        self.published: list[DomainEvent] = []
        self.dlq: list[dict[str, Any]] = []

    async def publish(self, event: DomainEvent) -> None:
        self.published.append(event)

    async def publish_dlq(
        self,
        *,
        original: DomainEvent,
        error: str,
        consumer_group: str,
        attempts: int,
    ) -> None:
        self.dlq.append(
            {
                "original": original,
                "error": error,
                "consumer_group": consumer_group,
                "attempts": attempts,
            }
        )
