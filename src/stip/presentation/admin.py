"""Admin operational endpoints (fictional local/dev use)."""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from stip.application.ledger.holds import CaptureHold
from stip.application.ledger.journal_builder import JournalBuilder
from stip.application.providers.use_cases import ProcessProviderCallback
from stip.application.reconciliation.service import ReconcileOpenPayments
from stip.infrastructure.dependencies import get_session
from stip.infrastructure.persistence.audit_repository import SqlAlchemyAuditRepository
from stip.infrastructure.persistence.hold_repository import (
    SqlAlchemyHoldRepository,
    SqlAlchemyPaymentIntentRepository,
)
from stip.infrastructure.persistence.idempotency_repository import (
    SqlAlchemyIdempotencyRepository,
)
from stip.infrastructure.persistence.journal_repository import SqlAlchemyJournalRepository
from stip.infrastructure.persistence.ledger_repository import SqlAlchemyLedgerRepository
from stip.infrastructure.persistence.outbox_repository import SqlAlchemyOutboxRepository
from stip.infrastructure.persistence.provider_callback_repository import (
    SqlAlchemyProviderCallbackRepository,
)
from stip.infrastructure.persistence.wallet_repository import SqlAlchemyWalletRepository
from stip.presentation.auth import AuthPrincipal, Scope, require_scopes

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["Admin"])


class ReconcileResponse(BaseModel):
    checked: int
    matched: int
    corrected: int
    skipped: int
    failed: int
    outstanding_exposure_minor: int
    items: list[dict[str, Any]] = Field(default_factory=list)


@router.post("/reconcile", response_model=ReconcileResponse)
async def run_reconciliation(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[AuthPrincipal, Depends(require_scopes(Scope.ADMIN))],
) -> ReconcileResponse:
    """Platform-admin reconciliation across tenants (trusted operational identity).

    Does not grant the caller access to tenant money-movement APIs; wallet
    tenancy remains enforced on those routes independently of ``admin``.
    """
    logger.info(
        "admin_reconcile_started actor_id=%s tenant_id=%s subject=%s",
        principal.actor_id,
        principal.tenant_id,
        principal.subject,
    )
    resolver = request.app.state.provider_resolver
    wallets = SqlAlchemyWalletRepository(session)
    ledger = SqlAlchemyLedgerRepository(session)
    idempotency = SqlAlchemyIdempotencyRepository(session)
    audits = SqlAlchemyAuditRepository(session)
    outbox = SqlAlchemyOutboxRepository(session)
    journals = JournalBuilder(SqlAlchemyJournalRepository(session))
    hold_repo = SqlAlchemyHoldRepository(session)
    settler = ProcessProviderCallback(
        resolver,
        SqlAlchemyProviderCallbackRepository(session),
        intents=SqlAlchemyPaymentIntentRepository(session),
        wallets=wallets,
        hold_repo=hold_repo,
        capture=CaptureHold(
            wallets=wallets,
            holds=hold_repo,
            idempotency=idempotency,
            audits=audits,
            outbox=outbox,
            journals=journals,
        ),
        ledger=ledger,
        journals=journals,
        audits=audits,
        outbox=outbox,
    )
    service = ReconcileOpenPayments(
        intents=SqlAlchemyPaymentIntentRepository(session),
        resolver=resolver,
        settler=settler,
        apply_corrections=True,
    )
    report = await service.execute(limit=100)
    return ReconcileResponse(
        checked=report.checked,
        matched=report.matched,
        corrected=report.corrected,
        skipped=report.skipped,
        failed=report.failed,
        outstanding_exposure_minor=report.outstanding_exposure_minor,
        items=report.items,
    )
