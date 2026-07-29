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

router = APIRouter(prefix="/wallets", tags=["Wallets"])


class CreateWalletRequest(BaseModel):
    """Create a wallet for an owner in a given currency."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "owner_id": "11111111-1111-1111-1111-111111111111",
                    "currency": "USD",
                }
            ]
        }
    )

    owner_id: UUID = Field(description="Owning user identifier (UUID).")
    currency: str = Field(
        min_length=3,
        max_length=3,
        description="ISO 4217 alphabetic currency code.",
        examples=["USD", "EUR", "GBP"],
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
    """Collection of wallets for an owner."""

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
        "Create an active wallet with zero available and pending balances for the given owner. "
        "Users may own multiple wallets (including multiple currencies)."
    ),
)
async def create_wallet(
    body: CreateWalletRequest,
    session: SessionDep,
) -> WalletResponse:
    use_case = get_create_wallet(session)
    try:
        result = await use_case.execute(
            CreateWalletCommand(owner_id=body.owner_id, currency=body.currency),
        )
    except DomainError as exc:
        raise _map_domain_error(exc) from exc
    return WalletResponse.from_result(result)


@router.get(
    "",
    response_model=WalletListResponse,
    summary="List wallets by owner",
    description="Return all wallets for ``owner_id``, newest first.",
)
async def list_wallets(
    session: SessionDep,
    owner_id: Annotated[UUID, Query(description="Owning user identifier.")],
) -> WalletListResponse:
    use_case = get_list_wallets(session)
    results = await use_case.execute(owner_id)
    items = [WalletResponse.from_result(item) for item in results]
    return WalletListResponse(items=items, count=len(items))


@router.get(
    "/{wallet_id}",
    response_model=WalletResponse,
    summary="Get wallet",
    description="Fetch a single wallet by id.",
    responses={404: {"description": "Wallet not found."}},
)
async def get_wallet(
    wallet_id: UUID,
    session: SessionDep,
) -> WalletResponse:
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
) -> WalletResponse:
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
) -> None:
    use_case = get_delete_wallet(session)
    try:
        await use_case.execute(wallet_id)
    except DomainError as exc:
        raise _map_domain_error(exc) from exc
