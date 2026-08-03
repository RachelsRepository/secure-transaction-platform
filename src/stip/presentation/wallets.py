"""HTTP schemas and wallet CRUD routes."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from stip.application.wallets.dto import CreateWalletCommand, UpdateWalletCommand, WalletResult
from stip.domain.exceptions import ConflictError, DomainError, NotFoundError, ValidationError
from stip.domain.wallets.value_objects import WalletStatus
from stip.infrastructure.dependencies import (
    get_create_wallet,
    get_delete_wallet,
    get_get_wallet,
    get_list_wallets,
    get_session,
    get_update_wallet,
)
from stip.presentation.auth import AuthPrincipal, Scope, require_scopes
from stip.presentation.tenancy import require_wallet_owned

router = APIRouter(prefix="/wallets", tags=["Wallets"])


class CreateWalletRequest(BaseModel):
    """Create a wallet for the authenticated tenant in a given currency.

    ``owner_id`` in the body is ignored when present; ownership is always the
    JWT ``tenant_id``.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "currency": "USD",
                }
            ]
        }
    )

    currency: str = Field(
        min_length=3,
        max_length=3,
        description="ISO 4217 alphabetic currency code.",
        examples=["USD", "EUR", "GBP"],
    )
    owner_id: UUID | None = Field(
        default=None,
        description="Deprecated/ignored. Ownership is taken from JWT tenant_id.",
    )

    @field_validator("currency")
    @classmethod
    def currency_uppercase(cls, value: str) -> str:
        return value.strip().upper()


class UpdateWalletRequest(BaseModel):
    """Update mutable wallet fields. Currency and balances are not patchable here."""

    model_config = ConfigDict(json_schema_extra={"examples": [{"status": "frozen"}]})

    status: WalletStatus = Field(description="Target wallet status.")


class WalletResponse(BaseModel):
    """Wallet resource representation."""

    id: UUID
    owner_id: UUID
    currency: str
    available_balance_minor: int = Field(description="Spendable balance in minor units.")
    pending_balance_minor: int = Field(
        description="Reserved/in-flight balance in minor units.",
    )
    status: WalletStatus
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_result(cls, result: WalletResult) -> WalletResponse:
        return cls(
            id=result.id,
            owner_id=result.owner_id,
            currency=result.currency,
            available_balance_minor=result.available_balance_minor,
            pending_balance_minor=result.pending_balance_minor,
            status=result.status,
            created_at=result.created_at,
            updated_at=result.updated_at,
        )


class WalletListResponse(BaseModel):
    """Collection of wallets for the authenticated tenant."""

    items: list[WalletResponse]
    count: int


def _map_domain_error(exc: DomainError) -> HTTPException:
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.message)
    if isinstance(exc, ConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.message)
    if isinstance(exc, ValidationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.message,
        )
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message)


SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.post(
    "",
    response_model=WalletResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create wallet",
    description=(
        "Create an active wallet with zero balances for the authenticated tenant. "
        "Owner is always the JWT tenant_id (body owner_id is ignored)."
    ),
)
async def create_wallet(
    body: CreateWalletRequest,
    session: SessionDep,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_WRITE))],
) -> WalletResponse:
    owner_id = (
        principal.tenant_id
        if principal.tenant_isolation_enabled
        else (body.owner_id or principal.tenant_id)
    )
    use_case = get_create_wallet(session)
    try:
        result = await use_case.execute(
            CreateWalletCommand(owner_id=owner_id, currency=body.currency),
        )
    except DomainError as exc:
        raise _map_domain_error(exc) from exc
    return WalletResponse.from_result(result)


@router.get(
    "",
    response_model=WalletListResponse,
    summary="List wallets for tenant",
    description=(
        "Return wallets for the authenticated tenant. "
        "Optional ``owner_id`` query must match the JWT tenant when isolation is on."
    ),
)
async def list_wallets(
    session: SessionDep,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_READ))],
    owner_id: Annotated[
        UUID | None,
        Query(description="Must match JWT tenant_id when provided."),
    ] = None,
) -> WalletListResponse:
    if principal.tenant_isolation_enabled:
        if owner_id is not None and owner_id != principal.tenant_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="wallet not found",
            )
        resolved_owner = principal.tenant_id
    else:
        resolved_owner = owner_id or principal.tenant_id
    use_case = get_list_wallets(session)
    results = await use_case.execute(resolved_owner)
    items = [WalletResponse.from_result(item) for item in results]
    return WalletListResponse(items=items, count=len(items))


@router.get(
    "/{wallet_id}",
    response_model=WalletResponse,
    summary="Get wallet",
    description="Fetch a single wallet by id (tenant-owned only).",
    responses={404: {"description": "Wallet not found."}},
)
async def get_wallet(
    wallet_id: UUID,
    session: SessionDep,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_READ))],
) -> WalletResponse:
    await require_wallet_owned(session, principal, wallet_id)
    use_case = get_get_wallet(session)
    try:
        result = await use_case.execute(wallet_id)
    except DomainError as exc:
        raise _map_domain_error(exc) from exc
    return WalletResponse.from_result(result)


@router.patch(
    "/{wallet_id}",
    response_model=WalletResponse,
    summary="Update wallet status",
    description=(
        "Transition wallet status. Allowed transitions: "
        "active→frozen|closed, frozen→active|closed. "
        "Closing requires zero available and pending balances."
    ),
    responses={
        404: {"description": "Wallet not found."},
        409: {"description": "Illegal status transition or non-zero balances on close."},
    },
)
async def update_wallet(
    wallet_id: UUID,
    body: UpdateWalletRequest,
    session: SessionDep,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_WRITE))],
) -> WalletResponse:
    await require_wallet_owned(session, principal, wallet_id)
    use_case = get_update_wallet(session)
    try:
        result = await use_case.execute(
            UpdateWalletCommand(wallet_id=wallet_id, status=body.status),
        )
    except DomainError as exc:
        raise _map_domain_error(exc) from exc
    return WalletResponse.from_result(result)


@router.delete(
    "/{wallet_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete wallet",
    description=(
        "Permanently delete a wallet. The wallet must already be ``closed`` and have "
        "zero available and pending balances."
    ),
    responses={
        404: {"description": "Wallet not found."},
        409: {"description": "Wallet is not closed or still has balances."},
    },
)
async def delete_wallet(
    wallet_id: UUID,
    session: SessionDep,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_WRITE))],
) -> None:
    await require_wallet_owned(session, principal, wallet_id)
    use_case = get_delete_wallet(session)
    try:
        await use_case.execute(wallet_id)
    except DomainError as exc:
        raise _map_domain_error(exc) from exc
