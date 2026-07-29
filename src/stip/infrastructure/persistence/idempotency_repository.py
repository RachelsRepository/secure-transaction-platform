"""SQLAlchemy idempotency repository."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stip.application.ledger.ports import IdempotencyRecord
from stip.infrastructure.persistence.idempotency_model import IdempotencyKeyModel


class SqlAlchemyIdempotencyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, *, actor_id: UUID, idempotency_key: str) -> IdempotencyRecord | None:
        statement = select(IdempotencyKeyModel).where(
            IdempotencyKeyModel.actor_id == actor_id,
            IdempotencyKeyModel.idempotency_key == idempotency_key,
        )
        model = await self._session.scalar(statement)
        if model is None:
            return None
        return IdempotencyRecord(
            actor_id=model.actor_id,
            idempotency_key=model.idempotency_key,
            request_hash=model.request_hash,
            transaction_id=model.transaction_id,
            response_payload=dict(model.response_payload),
        )

    async def create(self, record: IdempotencyRecord) -> IdempotencyRecord:
        model = IdempotencyKeyModel(
            id=uuid4(),
            actor_id=record.actor_id,
            idempotency_key=record.idempotency_key,
            request_hash=record.request_hash,
            transaction_id=record.transaction_id,
            response_payload=record.response_payload,
        )
        self._session.add(model)
        await self._session.flush()
        return record
