"""SQLAlchemy transactional outbox repository."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stip.application.messaging.constants import TRANSACTIONS_TOPIC
from stip.application.messaging.ports import OutboxMessage
from stip.domain.events.models import EVENT_SCHEMA_VERSION, DomainEvent, DomainEventType
from stip.infrastructure.persistence.outbox_model import OutboxMessageModel


class SqlAlchemyOutboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, event: DomainEvent) -> OutboxMessage:
        model = OutboxMessageModel(
            id=event.event_id,
            event_type=event.event_type.value,
            aggregate_type=event.aggregate_type,
            aggregate_id=event.aggregate_id,
            topic=TRANSACTIONS_TOPIC,
            payload=event.payload,
            headers={
                "correlation_id": str(event.correlation_id),
                "causation_id": str(event.causation_id) if event.causation_id else None,
                "occurred_at": event.occurred_at.isoformat(),
                "schema_version": event.schema_version,
            },
            publish_attempts=0,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return self._to_domain(model)

    async def add_many(self, events: list[DomainEvent]) -> list[OutboxMessage]:
        return [await self.add(event) for event in events]

    async def list_unpublished(self, *, limit: int = 100) -> list[OutboxMessage]:
        statement = (
            select(OutboxMessageModel)
            .where(OutboxMessageModel.published_at.is_(None))
            .order_by(OutboxMessageModel.created_at.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        rows = await self._session.scalars(statement)
        return [self._to_domain(model) for model in rows.all()]

    async def mark_published(self, message_id: UUID, *, published_at: datetime) -> None:
        model = await self._session.get(OutboxMessageModel, message_id)
        if model is None:
            return
        model.published_at = published_at
        model.last_error = None
        await self._session.flush()

    async def mark_publish_failure(self, message_id: UUID, *, error: str) -> None:
        model = await self._session.get(OutboxMessageModel, message_id)
        if model is None:
            return
        model.publish_attempts = int(model.publish_attempts) + 1
        model.last_error = error[:2000]
        await self._session.flush()

    def _to_domain(self, model: OutboxMessageModel) -> OutboxMessage:
        headers = dict(model.headers or {})
        causation = headers.get("causation_id")
        occurred_raw = headers.get("occurred_at")
        occurred_at = (
            datetime.fromisoformat(str(occurred_raw))
            if occurred_raw
            else model.created_at.astimezone(UTC)
        )
        event = DomainEvent(
            event_id=model.id,
            event_type=DomainEventType(model.event_type),
            aggregate_type=model.aggregate_type,
            aggregate_id=model.aggregate_id,
            occurred_at=occurred_at,
            correlation_id=UUID(str(headers["correlation_id"])),
            causation_id=UUID(str(causation)) if causation else None,
            payload=dict(model.payload),
            schema_version=int(headers.get("schema_version") or EVENT_SCHEMA_VERSION),
        )
        return OutboxMessage(
            id=model.id,
            event=event,
            created_at=model.created_at,
            published_at=model.published_at,
            publish_attempts=int(model.publish_attempts),
            last_error=model.last_error,
        )
