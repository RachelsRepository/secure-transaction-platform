"""Periodic reconciliation worker."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from stip.application.ledger.holds import CaptureHold
from stip.application.ledger.journal_builder import JournalBuilder
from stip.application.providers.use_cases import ProcessProviderCallback
from stip.application.reconciliation.service import ReconcileOpenPayments
from stip.infrastructure.config import get_settings
from stip.infrastructure.database import create_engine, create_session_factory
from stip.infrastructure.logging import configure_logging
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
from stip.infrastructure.providers.factory import build_provider_container
from stip.presentation.metrics import TX_TOTAL

logger = logging.getLogger(__name__)
_HEALTH_PATH = "/tmp/stip-reconciliation-healthy"  # noqa: S108


def _touch_health() -> None:
    with open(_HEALTH_PATH, "w", encoding="utf-8") as handle:
        handle.write("ok")


def _clear_health() -> None:
    try:
        os.remove(_HEALTH_PATH)
    except FileNotFoundError:
        return


def _build_settler(session: Any, resolver: Any) -> ProcessProviderCallback:
    wallets = SqlAlchemyWalletRepository(session)
    ledger = SqlAlchemyLedgerRepository(session)
    idempotency = SqlAlchemyIdempotencyRepository(session)
    audits = SqlAlchemyAuditRepository(session)
    outbox = SqlAlchemyOutboxRepository(session)
    journals = JournalBuilder(SqlAlchemyJournalRepository(session))
    hold_repo = SqlAlchemyHoldRepository(session)
    return ProcessProviderCallback(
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


async def run_once() -> None:
    settings = get_settings()
    configure_logging(log_level=settings.log_level, json_logs=settings.environment != "local")
    engine = create_engine(
        settings.database_url_str,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
    )
    session_factory = create_session_factory(engine)
    container = build_provider_container(settings)
    try:
        async with session_factory() as session:
            settler = _build_settler(session, container.resolver)
            service = ReconcileOpenPayments(
                intents=SqlAlchemyPaymentIntentRepository(session),
                resolver=container.resolver,
                settler=settler,
                apply_corrections=True,
            )
            report = await service.execute(limit=50)
            await session.commit()
            TX_TOTAL.labels(operation="reconciliation", result="ok").inc(report.checked)
            logger.info(
                "reconciliation_once checked=%s matched=%s corrected=%s skipped=%s failed=%s",
                report.checked,
                report.matched,
                report.corrected,
                report.skipped,
                report.failed,
            )
    finally:
        await container.aclose()
        await engine.dispose()


async def run() -> None:
    settings = get_settings()
    configure_logging(log_level=settings.log_level, json_logs=settings.environment != "local")
    if os.environ.get("STIP_RECONCILE_ONCE", "").lower() in {"1", "true", "yes"}:
        await run_once()
        return

    engine = create_engine(
        settings.database_url_str,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
    )
    session_factory = create_session_factory(engine)
    container = build_provider_container(settings)
    _touch_health()
    try:
        while True:
            async with session_factory() as session:
                settler = _build_settler(session, container.resolver)
                service = ReconcileOpenPayments(
                    intents=SqlAlchemyPaymentIntentRepository(session),
                    resolver=container.resolver,
                    settler=settler,
                    apply_corrections=True,
                )
                report = await service.execute(limit=50)
                await session.commit()
                TX_TOTAL.labels(operation="reconciliation", result="ok").inc(report.checked)
                logger.info(
                    "reconciliation_cycle checked=%s matched=%s corrected=%s "
                    "skipped=%s failed=%s exposure=%s",
                    report.checked,
                    report.matched,
                    report.corrected,
                    report.skipped,
                    report.failed,
                    report.outstanding_exposure_minor,
                )
            await asyncio.sleep(30)
    finally:
        await container.aclose()
        await engine.dispose()
        _clear_health()


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
