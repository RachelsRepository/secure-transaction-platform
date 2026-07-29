"""SQLAlchemy ledger repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stip.domain.ledger.entry import EntryStatus, EntryType, LedgerEntry
from stip.infrastructure.persistence.ledger_model import LedgerEntryModel


class SqlAlchemyLedgerRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: LedgerEntry) -> LedgerEntry:
        model = self._to_model(entry)
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return self._to_domain(model)

    async def get_by_id(self, entry_id: UUID) -> LedgerEntry | None:
        model = await self._session.get(LedgerEntryModel, entry_id)
        if model is None:
            return None
        return self._to_domain(model)

    async def save(self, entry: LedgerEntry) -> LedgerEntry:
        model = await self._session.get(LedgerEntryModel, entry.id)
        if model is None:
            msg = f"ledger entry {entry.id} not found for update"
            raise LookupError(msg)
        model.status = entry.status.value
        await self._session.flush()
        await self._session.refresh(model)
        return self._to_domain(model)

    async def sum_refunds_for(self, entry_id: UUID) -> int:
        statement = select(func.coalesce(func.sum(LedgerEntryModel.amount_minor), 0)).where(
            LedgerEntryModel.related_entry_id == entry_id,
            LedgerEntryModel.entry_type == EntryType.REFUND.value,
        )
        total = await self._session.scalar(statement)
        return int(total or 0)

    async def has_reversal_for(self, entry_id: UUID) -> bool:
        statement = (
            select(LedgerEntryModel.id)
            .where(
                LedgerEntryModel.related_entry_id == entry_id,
                LedgerEntryModel.entry_type == EntryType.REVERSAL.value,
            )
            .limit(1)
        )
        return await self._session.scalar(statement) is not None

    async def list_by_wallet(self, wallet_id: UUID, *, limit: int = 100) -> list[LedgerEntry]:
        statement = (
            select(LedgerEntryModel)
            .where(LedgerEntryModel.wallet_id == wallet_id)
            .order_by(LedgerEntryModel.created_at.desc())
            .limit(limit)
        )
        result = await self._session.scalars(statement)
        return [self._to_domain(model) for model in result.all()]

    @staticmethod
    def _to_model(entry: LedgerEntry) -> LedgerEntryModel:
        return LedgerEntryModel(
            id=entry.id,
            wallet_id=entry.wallet_id,
            entry_type=entry.entry_type.value,
            status=entry.status.value,
            amount_minor=entry.amount_minor,
            currency=entry.currency,
            actor_id=entry.actor_id,
            correlation_id=entry.correlation_id,
            related_entry_id=entry.related_entry_id,
            description=entry.description,
            created_at=entry.created_at,
        )

    @staticmethod
    def _to_domain(model: LedgerEntryModel) -> LedgerEntry:
        return LedgerEntry(
            id=model.id,
            wallet_id=model.wallet_id,
            entry_type=EntryType(model.entry_type),
            status=EntryStatus(model.status),
            amount_minor=int(model.amount_minor),
            currency=model.currency,
            actor_id=model.actor_id,
            correlation_id=model.correlation_id,
            related_entry_id=model.related_entry_id,
            description=model.description,
            created_at=model.created_at,
        )
