"""Transaction (ledger) HTTP API."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from stip.application.ledger.dto import PostTransactionCommand, TransactionResult
from stip.domain.exceptions import DomainError
from stip.domain.ledger.entry import EntryStatus, EntryType
from stip.domain.money import MAX_SUPPORTED_AMOUNT_MINOR
from stip.infrastructure.dependencies import (
    get_credit_wallet,
    get_debit_wallet,
    get_get_transaction,
    get_list_wallet_transactions,
    get_refund_transaction,
    get_reverse_transaction,
    get_session,
    get_transfer_funds,
)
from stip.presentation.auth import AuthPrincipal, Scope, require_scopes
from stip.presentation.errors import map_domain_error
from stip.presentation.tenancy import (
    require_transaction_owned,
    require_wallet_owned,
    require_wallets_same_tenant,
)

router = APIRouter(tags=["Transactions"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]
IdempotencyKeyHeader = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        description="Client-generated key ensuring at-most-once posting for this actor.",
        min_length=1,
        max_length=255,
    ),
]


class PostTransactionRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "wallet_id": "22222222-2222-2222-2222-222222222222",
                    "actor_id": "11111111-1111-1111-1111-111111111111",
                    "amount_minor": 2500,
                    "description": "Top-up",
                }
            ]
        }
    )

    wallet_id: UUID
    actor_id: UUID = Field(description="Acting principal (user or service identity).")
    amount_minor: int = Field(
        gt=0,
        le=MAX_SUPPORTED_AMOUNT_MINOR,
        description="Positive amount in minor currency units.",
    )
    description: str | None = Field(default=None, max_length=512)
    correlation_id: UUID | None = None


class RelatedTransactionRequest(PostTransactionRequest):
    related_transaction_id: UUID = Field(
        description="Original transaction id being refunded or reversed.",
    )


class TransferRequest(BaseModel):
    source_wallet_id: UUID
    destination_wallet_id: UUID
    actor_id: UUID
    amount_minor: int = Field(gt=0, le=MAX_SUPPORTED_AMOUNT_MINOR)
    description: str | None = Field(default=None, max_length=512)
    correlation_id: UUID | None = None


class TransactionResponse(BaseModel):
    id: UUID
    wallet_id: UUID
    entry_type: EntryType
    status: EntryStatus
    amount_minor: int
    currency: str
    actor_id: UUID
    correlation_id: UUID
    related_entry_id: UUID | None
    description: str | None
    created_at: datetime
    wallet_available_balance_minor: int | None = Field(
        default=None,
        description="Wallet available balance after the post (omitted on get/list).",
    )
    wallet_pending_balance_minor: int | None = None
    idempotent_replay: bool = False

    @classmethod
    def from_result(cls, result: TransactionResult) -> TransactionResponse:
        return cls(
            id=result.id,
            wallet_id=result.wallet_id,
            entry_type=result.entry_type,
            status=result.status,
            amount_minor=result.amount_minor,
            currency=result.currency,
            actor_id=result.actor_id,
            correlation_id=result.correlation_id,
            related_entry_id=result.related_entry_id,
            description=result.description,
            created_at=result.created_at,
            wallet_available_balance_minor=result.wallet_available_balance_minor,
            wallet_pending_balance_minor=result.wallet_pending_balance_minor,
            idempotent_replay=result.idempotent_replay,
        )


class TransactionListResponse(BaseModel):
    items: list[TransactionResponse]
    count: int


class TransferResponse(BaseModel):
    debit: TransactionResponse
    credit: TransactionResponse
    idempotent_replay: bool = False


def _command_from_post(
    body: PostTransactionRequest,
    idempotency_key: str,
    principal: AuthPrincipal,
    *,
    related_transaction_id: UUID | None = None,
) -> PostTransactionCommand:
    # Idempotency is scoped by tenant_id so identical keys never collide across tenants.
    # Body actor_id is not an authorization input.
    return PostTransactionCommand(
        wallet_id=body.wallet_id,
        actor_id=principal.tenant_id,
        amount_minor=body.amount_minor,
        idempotency_key=idempotency_key,
        correlation_id=body.correlation_id,
        description=body.description,
        related_transaction_id=related_transaction_id,
    )


@router.post(
    "/transactions/credits",
    response_model=TransactionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Credit wallet",
    description="Increase available balance. Requires ``Idempotency-Key`` header.",
)
async def credit_wallet(
    body: PostTransactionRequest,
    session: SessionDep,
    idempotency_key: IdempotencyKeyHeader,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_CREDIT))],
) -> TransactionResponse:
    await require_wallet_owned(session, principal, body.wallet_id)
    use_case = get_credit_wallet(session)
    try:
        result = await use_case.execute(_command_from_post(body, idempotency_key, principal))
    except DomainError as exc:
        raise map_domain_error(exc) from exc
    return TransactionResponse.from_result(result)


@router.post(
    "/transactions/debits",
    response_model=TransactionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Debit wallet",
    description=(
        "Decrease available balance. Fails with 409 on insufficient funds. "
        "Requires ``Idempotency-Key`` header."
    ),
)
async def debit_wallet(
    body: PostTransactionRequest,
    session: SessionDep,
    idempotency_key: IdempotencyKeyHeader,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_DEBIT))],
) -> TransactionResponse:
    await require_wallet_owned(session, principal, body.wallet_id)
    use_case = get_debit_wallet(session)
    try:
        result = await use_case.execute(_command_from_post(body, idempotency_key, principal))
    except DomainError as exc:
        raise map_domain_error(exc) from exc
    return TransactionResponse.from_result(result)


@router.post(
    "/transactions/refunds",
    response_model=TransactionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Refund a debit",
    description=(
        "Partial or full refund against a posted debit. Cannot exceed remaining "
        "refundable amount. Requires ``Idempotency-Key`` header."
    ),
)
async def refund_transaction(
    body: RelatedTransactionRequest,
    session: SessionDep,
    idempotency_key: IdempotencyKeyHeader,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_REFUND))],
) -> TransactionResponse:
    await require_wallet_owned(session, principal, body.wallet_id)
    await require_transaction_owned(session, principal, body.related_transaction_id)
    use_case = get_refund_transaction(session)
    try:
        result = await use_case.execute(
            _command_from_post(
                body,
                idempotency_key,
                principal,
                related_transaction_id=body.related_transaction_id,
            )
        )
    except DomainError as exc:
        raise map_domain_error(exc) from exc
    return TransactionResponse.from_result(result)


@router.post(
    "/transactions/reversals",
    response_model=TransactionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Reverse a credit or debit",
    description=(
        "Full reversal of a posted credit or debit. Debits with refunds cannot be reversed. "
        "``amount_minor`` must equal the original amount. Requires ``Idempotency-Key``."
    ),
)
async def reverse_transaction(
    body: RelatedTransactionRequest,
    session: SessionDep,
    idempotency_key: IdempotencyKeyHeader,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_REVERSAL))],
) -> TransactionResponse:
    await require_wallet_owned(session, principal, body.wallet_id)
    await require_transaction_owned(session, principal, body.related_transaction_id)
    use_case = get_reverse_transaction(session)
    try:
        result = await use_case.execute(
            _command_from_post(
                body,
                idempotency_key,
                principal,
                related_transaction_id=body.related_transaction_id,
            )
        )
    except DomainError as exc:
        raise map_domain_error(exc) from exc
    return TransactionResponse.from_result(result)


@router.post(
    "/transactions/transfers",
    response_model=TransferResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Transfer between wallets",
    description=(
        "Atomically move funds between two wallets of the same currency. "
        "Locks wallets in deterministic order. Requires ``Idempotency-Key``."
    ),
)
async def transfer_funds(
    body: TransferRequest,
    session: SessionDep,
    idempotency_key: IdempotencyKeyHeader,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_TRANSFER))],
) -> TransferResponse:
    from stip.application.ledger.transfer import TransferCommand

    # Cross-tenant transfers are forbidden; both wallets must be tenant-owned.
    await require_wallets_same_tenant(
        session,
        principal,
        body.source_wallet_id,
        body.destination_wallet_id,
    )
    use_case = get_transfer_funds(session)
    try:
        result = await use_case.execute(
            TransferCommand(
                source_wallet_id=body.source_wallet_id,
                destination_wallet_id=body.destination_wallet_id,
                actor_id=principal.tenant_id,
                amount_minor=body.amount_minor,
                idempotency_key=idempotency_key,
                correlation_id=body.correlation_id,
                description=body.description,
            )
        )
    except DomainError as exc:
        raise map_domain_error(exc) from exc
    return TransferResponse(
        debit=TransactionResponse.from_result(result.debit),
        credit=TransactionResponse.from_result(result.credit),
        idempotent_replay=result.debit.idempotent_replay,
    )


@router.get(
    "/transactions/{transaction_id}",
    response_model=TransactionResponse,
    summary="Get transaction",
    responses={404: {"description": "Transaction not found."}},
)
async def get_transaction(
    transaction_id: UUID,
    session: SessionDep,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_READ))],
) -> TransactionResponse:
    await require_transaction_owned(session, principal, transaction_id)
    use_case = get_get_transaction(session)
    try:
        result = await use_case.execute(transaction_id)
    except DomainError as exc:
        raise map_domain_error(exc) from exc
    return TransactionResponse.from_result(result)


@router.get(
    "/wallets/{wallet_id}/transactions",
    response_model=TransactionListResponse,
    summary="List wallet transactions",
    description="Return recent ledger entries for a wallet, newest first.",
)
async def list_wallet_transactions(
    wallet_id: UUID,
    session: SessionDep,
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.WALLET_READ))],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> TransactionListResponse:
    await require_wallet_owned(session, principal, wallet_id)
    use_case = get_list_wallet_transactions(session)
    results = await use_case.execute(wallet_id, limit=limit)
    items = [TransactionResponse.from_result(item) for item in results]
    return TransactionListResponse(items=items, count=len(items))
