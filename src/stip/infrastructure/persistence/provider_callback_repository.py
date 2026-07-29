"""SQLAlchemy repository for provider callback idempotency."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stip.domain.providers.models import (
    ProcessedCallback,
    ProviderEventType,
    ProviderName,
    ProviderPaymentStatus,
)
from stip.infrastructure.persistence.provider_callback_model import ProviderCallbackModel


class SqlAlchemyProviderCallbackRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_event_id(
        self,
        *,
        provider: ProviderName,
        event_id: str,
    ) -> ProcessedCallback | None:
        statement = select(ProviderCallbackModel).where(
            ProviderCallbackModel.provider == provider.value,
            ProviderCallbackModel.event_id == event_id,
        )
        model = await self._session.scalar(statement)
        if model is None:
            return None
        return self._to_domain(model)

    async def add(self, record: ProcessedCallback) -> ProcessedCallback:
        model = ProviderCallbackModel(
            id=record.id,
            provider=record.provider.value,
            event_id=record.event_id,
            event_type=record.event_type.value,
            external_payment_id=record.external_payment_id,
            status=record.status.value,
            processed_at=record.processed_at,
        )
        self._session.add(model)
        await self._session.flush()
        return record

    @staticmethod
    def _to_domain(model: ProviderCallbackModel) -> ProcessedCallback:
        return ProcessedCallback(
            id=model.id,
            provider=ProviderName(model.provider),
            event_id=model.event_id,
            duplicate=False,
            event_type=ProviderEventType(model.event_type),
            external_payment_id=model.external_payment_id,
            status=ProviderPaymentStatus(model.status),
            processed_at=model.processed_at,
        )
