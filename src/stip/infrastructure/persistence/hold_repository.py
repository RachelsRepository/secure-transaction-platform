"""SQLAlchemy repositories for holds and payment intents."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stip.domain.holds.hold import HoldStatus, WalletHold
from stip.domain.payments.intent import PaymentIntent, PaymentIntentStatus
from stip.domain.providers.models import ProviderName
from stip.infrastructure.persistence.accounting_models import PaymentIntentModel, WalletHoldModel


class SqlAlchemyHoldRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, hold: WalletHold) -> WalletHold:
        self._session.add(
            WalletHoldModel(
                id=hold.id,
                wallet_id=hold.wallet_id,
                amount_minor=hold.amount_minor,
                captured_minor=hold.captured_minor,
                released_minor=hold.released_minor,
                currency=hold.currency,
                status=hold.status.value,
                actor_id=hold.actor_id,
                correlation_id=hold.correlation_id,
                expires_at=hold.expires_at,
                created_at=hold.created_at,
                updated_at=hold.updated_at,
            )
        )
        await self._session.flush()
        return hold

    async def get_by_id(self, hold_id: UUID) -> WalletHold | None:
        model = await self._session.get(WalletHoldModel, hold_id)
        return None if model is None else self._to_domain(model)

    async def get_by_id_for_update(self, hold_id: UUID) -> WalletHold | None:
        result = await self._session.execute(
            select(WalletHoldModel).where(WalletHoldModel.id == hold_id).with_for_update()
        )
        model = result.scalar_one_or_none()
        return None if model is None else self._to_domain(model)

    async def save(self, hold: WalletHold) -> WalletHold:
        model = await self._session.get(WalletHoldModel, hold.id)
        if model is None:
            msg = f"hold {hold.id} not found"
            raise LookupError(msg)
        model.captured_minor = hold.captured_minor
        model.released_minor = hold.released_minor
        model.status = hold.status.value
        model.updated_at = hold.updated_at
        await self._session.flush()
        return hold

    @staticmethod
    def _to_domain(model: WalletHoldModel) -> WalletHold:
        return WalletHold(
            id=model.id,
            wallet_id=model.wallet_id,
            amount_minor=int(model.amount_minor),
            captured_minor=int(model.captured_minor),
            released_minor=int(model.released_minor),
            currency=model.currency,
            status=HoldStatus(model.status),
            actor_id=model.actor_id,
            correlation_id=model.correlation_id,
            expires_at=model.expires_at,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )


class SqlAlchemyPaymentIntentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, intent: PaymentIntent) -> PaymentIntent:
        self._session.add(
            PaymentIntentModel(
                id=intent.id,
                wallet_id=intent.wallet_id,
                provider=intent.provider.value,
                external_payment_id=intent.external_payment_id,
                amount_minor=intent.amount_minor,
                currency=intent.currency,
                status=intent.status.value,
                hold_id=intent.hold_id,
                ledger_entry_id=intent.ledger_entry_id,
                actor_id=intent.actor_id,
                correlation_id=intent.correlation_id,
                reference=intent.reference,
                created_at=intent.created_at,
                updated_at=intent.updated_at,
            )
        )
        await self._session.flush()
        return intent

    async def get_by_id(self, intent_id: UUID) -> PaymentIntent | None:
        model = await self._session.get(PaymentIntentModel, intent_id)
        return None if model is None else self._to_domain(model)

    async def get_by_external_id(
        self,
        *,
        provider: ProviderName,
        external_payment_id: str,
    ) -> PaymentIntent | None:
        result = await self._session.execute(
            select(PaymentIntentModel).where(
                PaymentIntentModel.provider == provider.value,
                PaymentIntentModel.external_payment_id == external_payment_id,
            )
        )
        model = result.scalar_one_or_none()
        return None if model is None else self._to_domain(model)

    async def get_by_external_id_for_update(
        self,
        *,
        provider: ProviderName,
        external_payment_id: str,
    ) -> PaymentIntent | None:
        result = await self._session.execute(
            select(PaymentIntentModel)
            .where(
                PaymentIntentModel.provider == provider.value,
                PaymentIntentModel.external_payment_id == external_payment_id,
            )
            .with_for_update()
        )
        model = result.scalar_one_or_none()
        return None if model is None else self._to_domain(model)

    async def list_open(self, *, limit: int = 100) -> list[PaymentIntent]:
        open_statuses = [
            PaymentIntentStatus.SUBMITTED.value,
            PaymentIntentStatus.PENDING.value,
            PaymentIntentStatus.HELD.value,
        ]
        result = await self._session.execute(
            select(PaymentIntentModel)
            .where(PaymentIntentModel.status.in_(open_statuses))
            .order_by(PaymentIntentModel.created_at.asc())
            .limit(limit)
        )
        return [self._to_domain(model) for model in result.scalars().all()]

    async def save(self, intent: PaymentIntent) -> PaymentIntent:
        model = await self._session.get(PaymentIntentModel, intent.id)
        if model is None:
            msg = f"payment intent {intent.id} not found"
            raise LookupError(msg)
        model.external_payment_id = intent.external_payment_id
        model.status = intent.status.value
        model.hold_id = intent.hold_id
        model.ledger_entry_id = intent.ledger_entry_id
        model.updated_at = intent.updated_at or datetime.now(UTC)
        await self._session.flush()
        return intent

    @staticmethod
    def _to_domain(model: PaymentIntentModel) -> PaymentIntent:
        return PaymentIntent(
            id=model.id,
            wallet_id=model.wallet_id,
            provider=ProviderName(model.provider),
            external_payment_id=model.external_payment_id,
            amount_minor=int(model.amount_minor),
            currency=model.currency,
            status=PaymentIntentStatus(model.status),
            hold_id=model.hold_id,
            ledger_entry_id=model.ledger_entry_id,
            actor_id=model.actor_id,
            correlation_id=model.correlation_id,
            reference=model.reference,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )
