"""Hold / capture / release HTTP API."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from stip.application.ledger.holds import (
    CaptureHold,
    HoldCommand,
    HoldMutationCommand,
    HoldResult,
    PlaceHold,
    ReleaseHold,
)
from stip.domain.exceptions import DomainError
from stip.domain.holds.hold import HoldStatus
from stip.domain.money import MAX_SUPPORTED_AMOUNT_MINOR
from stip.infrastructure.dependencies import (
    get_capture_hold,
    get_place_hold,
    get_release_hold,
    get_session,
)
from stip.presentation.auth import AuthPrincipal, Scope, require_scopes
from stip.presentation.errors import map_domain_error
from stip.presentation.tenancy import require_hold_owned, require_wallet_owned

router = APIRouter(prefix="/holds", tags=["Holds"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]
IdempotencyKeyHeader = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)]


class PlaceHoldRequest(BaseModel):
    wallet_id: UUID
    actor_id: UUID
    amount_minor: int = Field(gt=0, le=MAX_SUPPORTED_AMOUNT_MINOR)
    expires_at: datetime | None = None
    description: str | None = Field(default=None, max_length=512)
    correlation_id: UUID | None = None


class HoldMutationRequest(BaseModel):
    actor_id: UUID
    amount_minor: int | None = Field(default=None, gt=0, le=MAX_SUPPORTED_AMOUNT_MINOR)
    description: str | None = Field(default=None, max_length=512)


class HoldResponse(BaseModel):
    id: UUID
    wallet_id: UUID
    amount_minor: int
    captured_minor: int
    released_minor: int
    remaining_minor: int
    currency: str
    status: HoldStatus
    actor_id: UUID
    correlation_id: UUID
    expires_at: datetime | None
    created_at: datetime
    updated_at: datetime
    wallet_available_balance_minor: int | None = None
    wallet_pending_balance_minor: int | None = None
    idempotent_replay: bool = False

    @classmethod
    def from_result(cls, result: HoldResult) -> HoldResponse:
        return cls(
            id=result.id,
            wallet_id=result.wallet_id,
            amount_minor=result.amount_minor,
            captured_minor=result.captured_minor,
            released_minor=result.released_minor,
            remaining_minor=result.remaining_minor,
            currency=result.currency,
            status=result.status,
            actor_id=result.actor_id,
            correlation_id=result.correlation_id,
            expires_at=result.expires_at,
            created_at=result.created_at,
            updated_at=result.updated_at,
            wallet_available_balance_minor=result.wallet_available_balance_minor,
            wallet_pending_balance_minor=result.wallet_pending_balance_minor,
            idempotent_replay=result.idempotent_replay,
        )


@router.post("", response_model=HoldResponse, status_code=status.HTTP_201_CREATED)
async def place_hold(
    body: PlaceHoldRequest,
    session: SessionDep,
    idempotency_key: IdempotencyKeyHeader,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_HOLD))],
) -> HoldResponse:
    await require_wallet_owned(session, principal, body.wallet_id)
    use_case: PlaceHold = get_place_hold(session)
    try:
        result = await use_case.execute(
            HoldCommand(
                wallet_id=body.wallet_id,
                actor_id=principal.tenant_id,
                amount_minor=body.amount_minor,
                idempotency_key=idempotency_key,
                correlation_id=body.correlation_id,
                expires_at=body.expires_at,
                description=body.description,
            )
        )
    except DomainError as exc:
        raise map_domain_error(exc) from exc
    return HoldResponse.from_result(result)


@router.post("/{hold_id}/capture", response_model=HoldResponse, status_code=status.HTTP_200_OK)
async def capture_hold(
    hold_id: UUID,
    body: HoldMutationRequest,
    session: SessionDep,
    idempotency_key: IdempotencyKeyHeader,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_HOLD))],
) -> HoldResponse:
    await require_hold_owned(session, principal, hold_id)
    use_case: CaptureHold = get_capture_hold(session)
    try:
        result = await use_case.execute(
            HoldMutationCommand(
                hold_id=hold_id,
                actor_id=principal.tenant_id,
                amount_minor=body.amount_minor,
                idempotency_key=idempotency_key,
                description=body.description,
            )
        )
    except DomainError as exc:
        raise map_domain_error(exc) from exc
    return HoldResponse.from_result(result)


@router.post("/{hold_id}/release", response_model=HoldResponse, status_code=status.HTTP_200_OK)
async def release_hold(
    hold_id: UUID,
    body: HoldMutationRequest,
    session: SessionDep,
    idempotency_key: IdempotencyKeyHeader,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_HOLD))],
) -> HoldResponse:
    await require_hold_owned(session, principal, hold_id)
    use_case: ReleaseHold = get_release_hold(session)
    try:
        result = await use_case.execute(
            HoldMutationCommand(
                hold_id=hold_id,
                actor_id=principal.tenant_id,
                amount_minor=body.amount_minor,
                idempotency_key=idempotency_key,
                description=body.description,
            )
        )
    except DomainError as exc:
        raise map_domain_error(exc) from exc
    return HoldResponse.from_result(result)
