"""Tenant ownership enforcement for wallet-scoped resources.

Tenant identity comes exclusively from verified JWT claims (``tenant_id``).
Request bodies never authorize access. Wallet IDs alone are insufficient.

Cross-tenant transfers are forbidden. Platform ``admin`` scope unlocks
operational admin routes only; it does not bypass wallet ownership on
tenant money-movement APIs.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from stip.infrastructure.persistence.hold_repository import (
    SqlAlchemyHoldRepository,
    SqlAlchemyPaymentIntentRepository,
)
from stip.infrastructure.persistence.ledger_repository import SqlAlchemyLedgerRepository
from stip.infrastructure.persistence.wallet_repository import SqlAlchemyWalletRepository
from stip.presentation.auth import AuthPrincipal


def _not_found(resource: str = "resource") -> HTTPException:
    # Non-disclosure: do not reveal whether another tenant's resource exists.
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"{resource} not found",
    )


async def require_wallet_owned(
    session: AsyncSession,
    principal: AuthPrincipal,
    wallet_id: UUID,
    *,
    for_update: bool = False,
) -> None:
    """Ensure a wallet belongs to the caller's tenant (no-op when auth disabled)."""
    if not principal.tenant_isolation_enabled:
        return

    wallets = SqlAlchemyWalletRepository(session)
    wallet = (
        await wallets.get_by_id_for_update(wallet_id)
        if for_update
        else await wallets.get_by_id(wallet_id)
    )
    if wallet is None or wallet.owner_id != principal.tenant_id:
        raise _not_found("wallet")


async def require_wallets_same_tenant(
    session: AsyncSession,
    principal: AuthPrincipal,
    *wallet_ids: UUID,
) -> None:
    """Ensure every wallet exists and belongs to the authorized tenant."""
    if not principal.tenant_isolation_enabled:
        return
    owners: set[UUID] = set()
    wallets = SqlAlchemyWalletRepository(session)
    for wallet_id in wallet_ids:
        wallet = await wallets.get_by_id(wallet_id)
        if wallet is None or wallet.owner_id != principal.tenant_id:
            raise _not_found("wallet")
        owners.add(wallet.owner_id)
    if len(owners) > 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="cross-tenant transfers are forbidden",
        )


async def require_hold_owned(
    session: AsyncSession,
    principal: AuthPrincipal,
    hold_id: UUID,
) -> None:
    """Verify hold's wallet belongs to the caller tenant."""
    if not principal.tenant_isolation_enabled:
        return
    hold = await SqlAlchemyHoldRepository(session).get_by_id(hold_id)
    if hold is None:
        raise _not_found("hold")
    await require_wallet_owned(session, principal, hold.wallet_id)


async def require_transaction_owned(
    session: AsyncSession,
    principal: AuthPrincipal,
    transaction_id: UUID,
) -> None:
    """Verify transaction wallet belongs to the caller tenant."""
    if not principal.tenant_isolation_enabled:
        return
    entry = await SqlAlchemyLedgerRepository(session).get_by_id(transaction_id)
    if entry is None:
        raise _not_found("transaction")
    await require_wallet_owned(session, principal, entry.wallet_id)


async def require_payment_intent_owned(
    session: AsyncSession,
    principal: AuthPrincipal,
    intent_id: UUID,
) -> None:
    if not principal.tenant_isolation_enabled:
        return
    intent = await SqlAlchemyPaymentIntentRepository(session).get_by_id(intent_id)
    if intent is None:
        raise _not_found("payment")
    await require_wallet_owned(session, principal, intent.wallet_id)
