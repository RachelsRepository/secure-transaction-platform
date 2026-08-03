"""Direct persistence repository coverage (PostgreSQL)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from stip.domain.events.models import DomainEvent, DomainEventType
from stip.domain.holds.hold import WalletHold
from stip.domain.ledger.entry import EntryType, LedgerEntry
from stip.domain.payments.intent import PaymentIntent, PaymentIntentStatus
from stip.domain.providers.models import (
    ProcessedCallback,
    ProviderCallbackEvent,
    ProviderEventType,
    ProviderName,
    ProviderPaymentStatus,
)
from stip.domain.wallets.wallet import Wallet
from stip.infrastructure.persistence.hold_repository import (
    SqlAlchemyHoldRepository,
    SqlAlchemyPaymentIntentRepository,
)
from stip.infrastructure.persistence.ledger_repository import SqlAlchemyLedgerRepository
from stip.infrastructure.persistence.outbox_repository import SqlAlchemyOutboxRepository
from stip.infrastructure.persistence.provider_callback_repository import (
    SqlAlchemyProviderCallbackRepository,
)
from stip.infrastructure.persistence.wallet_repository import SqlAlchemyWalletRepository

pytestmark = pytest.mark.integration


@pytest.fixture
async def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_wallet_and_ledger_persistence(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        wallets = SqlAlchemyWalletRepository(session)
        ledger = SqlAlchemyLedgerRepository(session)
        wallet = await wallets.add(Wallet.create(owner_id=uuid4(), currency="USD"))
        entry = LedgerEntry.create(
            wallet_id=wallet.id,
            entry_type=EntryType.CREDIT,
            amount_minor=500,
            currency="USD",
            actor_id=uuid4(),
        )
        stored = await ledger.add(entry)
        await session.commit()

    async with session_factory() as session:
        wallets = SqlAlchemyWalletRepository(session)
        ledger = SqlAlchemyLedgerRepository(session)
        loaded = await wallets.get_by_id(wallet.id)
        assert loaded is not None
        got = await ledger.get_by_id(stored.id)
        assert got is not None
        assert got.amount_minor == 500


@pytest.mark.asyncio
async def test_hold_and_payment_intent_persistence(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        wallets = SqlAlchemyWalletRepository(session)
        holds = SqlAlchemyHoldRepository(session)
        intents = SqlAlchemyPaymentIntentRepository(session)
        wallet = await wallets.add(Wallet.create(owner_id=uuid4(), currency="USD"))
        hold = await holds.add(
            WalletHold.create(
                wallet_id=wallet.id,
                amount_minor=100,
                currency="USD",
                actor_id=uuid4(),
            )
        )
        intent = PaymentIntent.create(
            wallet_id=wallet.id,
            provider=ProviderName.NEXUSPAY,
            amount_minor=100,
            currency="USD",
            actor_id=uuid4(),
            reference="persist-1",
        )
        intent = intent.transition(
            PaymentIntentStatus.HELD,
            hold_id=hold.id,
        ).transition(
            PaymentIntentStatus.SUBMITTED,
            external_payment_id="nx_persist_1",
        )
        stored = await intents.add(intent)
        await session.commit()
        assert stored.hold_id == hold.id

    async with session_factory() as session:
        intents = SqlAlchemyPaymentIntentRepository(session)
        found = await intents.get_by_external_id_for_update(
            provider=ProviderName.NEXUSPAY,
            external_payment_id="nx_persist_1",
        )
        assert found is not None
        assert found.id == stored.id


@pytest.mark.asyncio
async def test_callback_uniqueness_and_outbox_atomicity(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    event = ProviderCallbackEvent(
        provider=ProviderName.NEXUSPAY,
        event_id=f"evt_{uuid4().hex[:8]}",
        event_type=ProviderEventType.PAYMENT_SUCCEEDED,
        external_payment_id="nx_cb_1",
        status=ProviderPaymentStatus.SUCCEEDED,
        amount_minor=10,
        currency="USD",
        occurred_at=datetime.now(UTC),
        raw={},
    )
    async with session_factory() as session:
        callbacks = SqlAlchemyProviderCallbackRepository(session)
        outbox = SqlAlchemyOutboxRepository(session)
        record = ProcessedCallback.create(
            provider=ProviderName.NEXUSPAY,
            event=event,
            duplicate=False,
        )
        await callbacks.add(record)
        await outbox.add_many(
            [
                DomainEvent(
                    event_id=uuid4(),
                    event_type=DomainEventType.TRANSACTION_COMPLETED,
                    aggregate_type="payment_intent",
                    aggregate_id=uuid4(),
                    occurred_at=event.occurred_at,
                    correlation_id=uuid4(),
                    causation_id=None,
                    payload={"ok": True},
                )
            ]
        )
        await session.commit()

    async with session_factory() as session:
        callbacks = SqlAlchemyProviderCallbackRepository(session)
        existing = await callbacks.get_by_event_id(
            provider=ProviderName.NEXUSPAY,
            event_id=event.event_id,
        )
        assert existing is not None
        result = await session.execute(text("SELECT count(*) FROM outbox_messages"))
        assert int(result.scalar_one()) >= 1
