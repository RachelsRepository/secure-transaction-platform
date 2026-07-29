"""Outbox and messaging application ports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from stip.domain.events.models import DomainEvent


@dataclass(frozen=True, slots=True)
class OutboxMessage:
    id: UUID
    event: DomainEvent
    created_at: datetime
    published_at: datetime | None
    publish_attempts: int
    last_error: str | None


class OutboxRepository(Protocol):
    async def add(self, event: DomainEvent) -> OutboxMessage: ...

    async def add_many(self, events: list[DomainEvent]) -> list[OutboxMessage]: ...

    async def list_unpublished(self, *, limit: int = 100) -> list[OutboxMessage]: ...

    async def mark_published(self, message_id: UUID, *, published_at: datetime) -> None: ...

    async def mark_publish_failure(self, message_id: UUID, *, error: str) -> None: ...


class EventPublisher(Protocol):
    async def publish(self, event: DomainEvent) -> None: ...

    async def publish_dlq(
        self,
        *,
        original: DomainEvent,
        error: str,
        consumer_group: str,
        attempts: int,
    ) -> None: ...


class EventHandler(Protocol):
    """Consumer-side handler for a domain event."""

    name: str

    async def handle(self, event: DomainEvent) -> None: ...


class EventProjection(Protocol):
    """Outbound sink for consumer-side side effects (notify / metrics / reconcile)."""

    async def record_notification(self, record: dict[str, Any]) -> None: ...

    async def record_analytics(self, record: dict[str, Any]) -> None: ...

    async def record_reconciliation(self, record: dict[str, Any]) -> None: ...
