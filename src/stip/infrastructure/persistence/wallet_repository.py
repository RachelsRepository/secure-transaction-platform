"""SQLAlchemy implementation of WalletRepository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stip.domain.wallets.value_objects import WalletStatus
from stip.domain.wallets.wallet import Wallet
from stip.infrastructure.persistence.wallet_model import WalletModel


class SqlAlchemyWalletRepository:
    """Postgres-backed wallet repository (flush-only; unit of work commits)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, wallet: Wallet) -> Wallet:
        model = self._to_model(wallet)
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return self._to_domain(model)

    async def get_by_id(self, wallet_id: UUID) -> Wallet | None:
        model = await self._session.get(WalletModel, wallet_id)
        if model is None:
            return None
        return self._to_domain(model)

    async def get_by_id_for_update(self, wallet_id: UUID) -> Wallet | None:
        statement = select(WalletModel).where(WalletModel.id == wallet_id).with_for_update()
        model = await self._session.scalar(statement)
        if model is None:
            return None
        return self._to_domain(model)

    async def list_by_owner(self, owner_id: UUID) -> list[Wallet]:
        statement = (
            select(WalletModel)
            .where(WalletModel.owner_id == owner_id)
            .order_by(WalletModel.created_at.desc())
        )
        result = await self._session.scalars(statement)
        return [self._to_domain(model) for model in result.all()]

    async def save(self, wallet: Wallet) -> Wallet:
        model = await self._session.get(WalletModel, wallet.id)
        if model is None:
            msg = f"wallet {wallet.id} not found for update"
            raise LookupError(msg)
        model.owner_id = wallet.owner_id
        model.currency = wallet.currency
        model.available_balance_minor = wallet.available_balance_minor
        model.pending_balance_minor = wallet.pending_balance_minor
        model.status = wallet.status.value
        model.updated_at = wallet.updated_at
        await self._session.flush()
        await self._session.refresh(model)
        return self._to_domain(model)

    async def delete(self, wallet_id: UUID) -> None:
        model = await self._session.get(WalletModel, wallet_id)
        if model is None:
            msg = f"wallet {wallet_id} not found for delete"
            raise LookupError(msg)
        await self._session.delete(model)
        await self._session.flush()

    @staticmethod
    def _to_model(wallet: Wallet) -> WalletModel:
        return WalletModel(
            id=wallet.id,
            owner_id=wallet.owner_id,
            currency=wallet.currency,
            available_balance_minor=wallet.available_balance_minor,
            pending_balance_minor=wallet.pending_balance_minor,
            status=wallet.status.value,
            created_at=wallet.created_at,
            updated_at=wallet.updated_at,
        )

    @staticmethod
    def _to_domain(model: WalletModel) -> Wallet:
        return Wallet(
            id=model.id,
            owner_id=model.owner_id,
            currency=model.currency,
            available_balance_minor=int(model.available_balance_minor),
            pending_balance_minor=int(model.pending_balance_minor),
            status=WalletStatus(model.status),
            created_at=model.created_at,
            updated_at=model.updated_at,
        )
