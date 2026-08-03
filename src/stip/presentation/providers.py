"""Provider integration HTTP API."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from stip.application.providers.use_cases import (
    CreateProviderPayment,
    CreateProviderPaymentCommand,
    GetProviderPayment,
    ProcessProviderCallback,
    ProcessProviderCallbackCommand,
    ProviderResolver,
)
from stip.domain.exceptions import DomainError
from stip.domain.providers.models import (
    PermanentProviderError,
    ProviderEventType,
    ProviderName,
    ProviderPaymentStatus,
    TemporaryProviderError,
)
from stip.infrastructure.dependencies import get_process_provider_callback
from stip.presentation.errors import map_domain_error

router = APIRouter(prefix="/providers", tags=["Providers"])


class CreateProviderPaymentRequest(BaseModel):
    amount_minor: int = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)
    reference: str = Field(min_length=1, max_length=128)
    metadata: dict[str, str] = Field(default_factory=dict)


class ProviderPaymentResponse(BaseModel):
    provider: ProviderName
    external_id: str
    status: ProviderPaymentStatus
    amount_minor: int
    currency: str
    reference: str
    raw: dict[str, Any]


class ProviderCallbackResponse(BaseModel):
    id: UUID
    provider: ProviderName
    event_id: str
    duplicate: bool
    event_type: ProviderEventType
    external_payment_id: str
    status: ProviderPaymentStatus
    processed_at: datetime


class ProviderListResponse(BaseModel):
    items: list[ProviderName]


def get_provider_resolver(request: Request) -> ProviderResolver:
    resolver: ProviderResolver = request.app.state.provider_resolver
    return resolver


def _map_provider_error(exc: DomainError) -> HTTPException:
    if isinstance(exc, TemporaryProviderError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=exc.message,
        )
    if isinstance(exc, PermanentProviderError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.message,
        )
    return map_domain_error(exc)


@router.get(
    "",
    response_model=ProviderListResponse,
    summary="List configured providers",
)
async def list_providers(
    resolver: Annotated[ProviderResolver, Depends(get_provider_resolver)],
) -> ProviderListResponse:
    return ProviderListResponse(items=resolver.names())


@router.post(
    "/{provider}/payments",
    response_model=ProviderPaymentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create provider payment",
    description=(
        "Outbound call through the provider adapter (Message Translator + Retry Gateway). "
        "Requires ``Idempotency-Key``."
    ),
)
async def create_provider_payment(
    provider: ProviderName,
    body: CreateProviderPaymentRequest,
    resolver: Annotated[ProviderResolver, Depends(get_provider_resolver)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> ProviderPaymentResponse:
    use_case = CreateProviderPayment(resolver)
    try:
        result = await use_case.execute(
            CreateProviderPaymentCommand(
                provider=provider,
                amount_minor=body.amount_minor,
                currency=body.currency,
                reference=body.reference,
                idempotency_key=idempotency_key,
                metadata=body.metadata,
            )
        )
    except DomainError as exc:
        raise _map_provider_error(exc) from exc
    return ProviderPaymentResponse(
        provider=result.provider,
        external_id=result.external_id,
        status=result.status,
        amount_minor=result.amount_minor,
        currency=result.currency,
        reference=result.reference,
        raw=result.raw,
    )


@router.get(
    "/{provider}/payments/{external_id}",
    response_model=ProviderPaymentResponse,
    summary="Get provider payment",
)
async def get_provider_payment(
    provider: ProviderName,
    external_id: str,
    resolver: Annotated[ProviderResolver, Depends(get_provider_resolver)],
) -> ProviderPaymentResponse:
    use_case = GetProviderPayment(resolver)
    try:
        result = await use_case.execute(provider=provider, external_id=external_id)
    except DomainError as exc:
        raise _map_provider_error(exc) from exc
    return ProviderPaymentResponse(
        provider=result.provider,
        external_id=result.external_id,
        status=result.status,
        amount_minor=result.amount_minor,
        currency=result.currency,
        reference=result.reference,
        raw=result.raw,
    )


@router.post(
    "/{provider}/callbacks",
    response_model=ProviderCallbackResponse,
    status_code=status.HTTP_200_OK,
    summary="Receive provider callback",
    description=(
        "Idempotent Receiver for provider webhooks. Duplicate ``event_id`` values return "
        "``duplicate=true`` without reprocessing. Tenant ownership is derived from the "
        "persisted payment intent / wallet association — callback payloads cannot spoof tenancy."
    ),
)
async def receive_provider_callback(
    provider: ProviderName,
    request: Request,
    use_case: Annotated[ProcessProviderCallback, Depends(get_process_provider_callback)],
) -> ProviderCallbackResponse:
    body = await request.body()
    headers = {key: value for key, value in request.headers.items()}
    try:
        result = await use_case.execute(
            ProcessProviderCallbackCommand(provider=provider, headers=headers, body=body)
        )
    except DomainError as exc:
        raise _map_provider_error(exc) from exc
    return ProviderCallbackResponse(
        id=result.id,
        provider=result.provider,
        event_id=result.event_id,
        duplicate=result.duplicate,
        event_type=result.event_type,
        external_payment_id=result.external_payment_id,
        status=result.status,
        processed_at=result.processed_at,
    )
