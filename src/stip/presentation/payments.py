"""Payment intent HTTP API."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from stip.application.payments.use_cases import SubmitPaymentIntent, SubmitPaymentIntentCommand
from stip.domain.exceptions import DomainError
from stip.domain.money import MAX_SUPPORTED_AMOUNT_MINOR
from stip.domain.payments.intent import PaymentIntentStatus
from stip.domain.providers.models import ProviderName
from stip.infrastructure.dependencies import get_session, get_submit_payment_intent
from stip.presentation.auth import AuthPrincipal, Scope, require_scopes
from stip.presentation.errors import map_domain_error
from stip.presentation.tenancy import require_wallet_owned

router = APIRouter(prefix="/payments", tags=["Payments"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]
IdempotencyKeyHeader = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)]


class SubmitPaymentRequest(BaseModel):
    wallet_id: UUID
    actor_id: UUID
    provider: ProviderName
    amount_minor: int = Field(gt=0, le=MAX_SUPPORTED_AMOUNT_MINOR)
    currency: str = Field(min_length=3, max_length=3)
    reference: str = Field(min_length=1, max_length=128)
    metadata: dict[str, str] = Field(default_factory=dict)
    place_hold: bool = True
    correlation_id: UUID | None = None


class PaymentIntentResponse(BaseModel):
    id: UUID
    wallet_id: UUID
    provider: ProviderName
    external_payment_id: str | None
    amount_minor: int
    currency: str
    status: PaymentIntentStatus
    hold_id: UUID | None
    ledger_entry_id: UUID | None
    actor_id: UUID
    correlation_id: UUID
    reference: str
    created_at: datetime
    updated_at: datetime


@router.post("", response_model=PaymentIntentResponse, status_code=status.HTTP_201_CREATED)
async def submit_payment(
    body: SubmitPaymentRequest,
    request: Request,
    session: SessionDep,
    idempotency_key: IdempotencyKeyHeader,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.PROVIDER_WRITE))],
) -> PaymentIntentResponse:
    await require_wallet_owned(session, principal, body.wallet_id)
    use_case: SubmitPaymentIntent = get_submit_payment_intent(request, session)
    try:
        intent = await use_case.execute(
            SubmitPaymentIntentCommand(
                wallet_id=body.wallet_id,
                actor_id=principal.tenant_id,
                provider=body.provider,
                amount_minor=body.amount_minor,
                currency=body.currency,
                reference=body.reference,
                idempotency_key=idempotency_key,
                metadata=body.metadata,
                place_hold=body.place_hold,
                correlation_id=body.correlation_id,
            )
        )
    except DomainError as exc:
        raise map_domain_error(exc) from exc
    return PaymentIntentResponse(
        id=intent.id,
        wallet_id=intent.wallet_id,
        provider=intent.provider,
        external_payment_id=intent.external_payment_id,
        amount_minor=intent.amount_minor,
        currency=intent.currency,
        status=intent.status,
        hold_id=intent.hold_id,
        ledger_entry_id=intent.ledger_entry_id,
        actor_id=intent.actor_id,
        correlation_id=intent.correlation_id,
        reference=intent.reference,
        created_at=intent.created_at,
        updated_at=intent.updated_at,
    )
