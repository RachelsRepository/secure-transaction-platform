"""Database rollback preserves financial invariants."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from stip.application.ledger.dto import PostTransactionCommand
from stip.application.ledger.journal_builder import JournalBuilder
from stip.application.ledger.use_cases import CreditWallet
from stip.domain.wallets.wallet import Wallet
from stip.infrastructure.persistence.audit_repository import SqlAlchemyAuditRepository
from stip.infrastructure.persistence.idempotency_repository import (
    SqlAlchemyIdempotencyRepository,
)
from stip.infrastructure.persistence.journal_repository import SqlAlchemyJournalRepository
from stip.infrastructure.persistence.ledger_repository import SqlAlchemyLedgerRepository
from stip.infrastructure.persistence.outbox_repository import SqlAlchemyOutboxRepository
from stip.infrastructure.persistence.wallet_repository import SqlAlchemyWalletRepository

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_credit_rollback_leaves_no_partial_state(engine: AsyncEngine) -> None:
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        wallets = SqlAlchemyWalletRepository(session)
        wallet = await wallets.add(Wallet.create(owner_id=uuid4(), currency="USD"))
        await session.commit()
        wallet_id = wallet.id

    async with factory() as session:
        wallets = SqlAlchemyWalletRepository(session)
        ledger = SqlAlchemyLedgerRepository(session)
        idem = SqlAlchemyIdempotencyRepository(session)
        audits = SqlAlchemyAuditRepository(session)
        outbox = SqlAlchemyOutboxRepository(session)
        journals = JournalBuilder(SqlAlchemyJournalRepository(session))
        use_case = CreditWallet(
            wallets=wallets,
            ledger=ledger,
            idempotency=idem,
            audits=audits,
            outbox=outbox,
            journals=journals,
        )
        await use_case.execute(
            PostTransactionCommand(
                wallet_id=wallet_id,
                actor_id=uuid4(),
                amount_minor=500,
                idempotency_key=f"rollback-{uuid4()}",
            )
        )
        await session.rollback()

    async with factory() as session:
        wallets = SqlAlchemyWalletRepository(session)
        ledger = SqlAlchemyLedgerRepository(session)
        loaded = await wallets.get_by_id(wallet_id)
        assert loaded is not None
        assert loaded.available_balance_minor == 0
        entries = await ledger.list_by_wallet(wallet_id, limit=10)
        assert entries == []
