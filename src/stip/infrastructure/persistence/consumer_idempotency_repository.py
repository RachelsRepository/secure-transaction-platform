"""Durable consumer idempotency repository."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from stip.infrastructure.persistence.consumer_idempotency_model import (
    ConsumerProcessedEventModel,
)


class SqlAlchemyConsumerIdempotencyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def already_processed(self, *, consumer_name: str, event_id: UUID) -> bool:
        statement = select(ConsumerProcessedEventModel.id).where(
            ConsumerProcessedEventModel.consumer_name == consumer_name,
            ConsumerProcessedEventModel.event_id == event_id,
        )
        return await self._session.scalar(statement) is not None

    async def try_claim(
        self,
        *,
        consumer_name: str,
        event_id: UUID,
        aggregate_id: UUID,
        event_type: str,
        effect_key: str,
    ) -> bool:
        """Atomically claim processing. Returns True if this caller owns the effect."""
        statement = (
            insert(ConsumerProcessedEventModel)
            .values(
                id=uuid4(),
                consumer_name=consumer_name,
                event_id=event_id,
                aggregate_id=aggregate_id,
                event_type=event_type,
                effect_key=effect_key,
            )
            .on_conflict_do_nothing(
                constraint="uq_consumer_processed_events_name_event",
            )
            .returning(ConsumerProcessedEventModel.id)
        )
        result = await self._session.execute(statement)
        claimed = result.scalar_one_or_none() is not None
        return claimed
