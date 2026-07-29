"""FastAPI dependency providers for infrastructure adapters."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from stip.application.ledger.use_cases import (
    CreditWallet,
    DebitWallet,
    GetTransaction,
    ListWalletTransactions,
    RefundTransaction,
    ReverseTransaction,
)
from stip.application.providers.use_cases import ProcessProviderCallback, ProviderResolver
from stip.application.wallets.use_cases import (
    CreateWallet,
    DeleteWallet,
    GetWallet,
    ListWallets,
    UpdateWallet,
)
from stip.infrastructure.persistence.audit_repository import SqlAlchemyAuditRepository
from stip.infrastructure.persistence.idempotency_repository import (
    SqlAlchemyIdempotencyRepository,
)
from stip.infrastructure.persistence.ledger_repository import SqlAlchemyLedgerRepository
from stip.infrastructure.persistence.outbox_repository import SqlAlchemyOutboxRepository
from stip.infrastructure.persistence.provider_callback_repository import (
    SqlAlchemyProviderCallbackRepository,
)
from stip.infrastructure.persistence.wallet_repository import SqlAlchemyWalletRepository


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield a request-scoped session; commit on success, rollback on error."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    session = session_factory()
    try:
        yield session
    except Exception:
        await session.rollback()
        raise
    else:
        await session.commit()
    finally:
        await session.close()


def get_create_wallet(session: AsyncSession) -> CreateWallet:
    return CreateWallet(SqlAlchemyWalletRepository(session))


def get_get_wallet(session: AsyncSession) -> GetWallet:
    return GetWallet(SqlAlchemyWalletRepository(session))


def get_list_wallets(session: AsyncSession) -> ListWallets:
    return ListWallets(SqlAlchemyWalletRepository(session))


def get_update_wallet(session: AsyncSession) -> UpdateWallet:
    return UpdateWallet(SqlAlchemyWalletRepository(session))


def get_delete_wallet(session: AsyncSession) -> DeleteWallet:
    return DeleteWallet(SqlAlchemyWalletRepository(session))


def _ledger_deps(
    session: AsyncSession,
) -> tuple[
    SqlAlchemyWalletRepository,
    SqlAlchemyLedgerRepository,
    SqlAlchemyIdempotencyRepository,
    SqlAlchemyAuditRepository,
    SqlAlchemyOutboxRepository,
]:
    return (
        SqlAlchemyWalletRepository(session),
        SqlAlchemyLedgerRepository(session),
        SqlAlchemyIdempotencyRepository(session),
        SqlAlchemyAuditRepository(session),
        SqlAlchemyOutboxRepository(session),
    )


def get_credit_wallet(session: AsyncSession) -> CreditWallet:
    wallets, ledger, idempotency, audits, outbox = _ledger_deps(session)
    return CreditWallet(
        wallets=wallets,
        ledger=ledger,
        idempotency=idempotency,
        audits=audits,
        outbox=outbox,
    )


def get_debit_wallet(session: AsyncSession) -> DebitWallet:
    wallets, ledger, idempotency, audits, outbox = _ledger_deps(session)
    return DebitWallet(
        wallets=wallets,
        ledger=ledger,
        idempotency=idempotency,
        audits=audits,
        outbox=outbox,
    )


def get_refund_transaction(session: AsyncSession) -> RefundTransaction:
    wallets, ledger, idempotency, audits, outbox = _ledger_deps(session)
    return RefundTransaction(
        wallets=wallets,
        ledger=ledger,
        idempotency=idempotency,
        audits=audits,
        outbox=outbox,
    )


def get_reverse_transaction(session: AsyncSession) -> ReverseTransaction:
    wallets, ledger, idempotency, audits, outbox = _ledger_deps(session)
    return ReverseTransaction(
        wallets=wallets,
        ledger=ledger,
        idempotency=idempotency,
        audits=audits,
        outbox=outbox,
    )


def get_get_transaction(session: AsyncSession) -> GetTransaction:
    return GetTransaction(SqlAlchemyLedgerRepository(session))


def get_list_wallet_transactions(session: AsyncSession) -> ListWalletTransactions:
    return ListWalletTransactions(SqlAlchemyLedgerRepository(session))


def get_process_provider_callback(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ProcessProviderCallback:
    resolver: ProviderResolver = request.app.state.provider_resolver
    return ProcessProviderCallback(
        resolver,
        SqlAlchemyProviderCallbackRepository(session),
    )
