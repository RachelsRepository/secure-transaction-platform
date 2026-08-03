"""Reconciliation of open payment intents against provider state."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from stip.domain.payments.intent import PaymentIntent, PaymentIntentStatus
from stip.domain.providers.models import ProviderName, ProviderPaymentStatus
from stip.infrastructure.persistence.hold_repository import SqlAlchemyPaymentIntentRepository


class ReconciliationClass(StrEnum):
    MATCH = "match"
    DELAYED = "delayed"
    MISSING_CALLBACK = "missing_callback"
    AMOUNT_MISMATCH = "amount_mismatch"
    PROVIDER_ONLY = "provider_only"
    INTERNAL_ONLY = "internal_only"
    FAILED = "failed"
    CORRECTED = "corrected"


class PaymentSettler(Protocol):
    async def settle_intent(self, intent: PaymentIntent) -> None: ...

    async def fail_intent(self, intent: PaymentIntent) -> None: ...


class ProviderResolverProtocol(Protocol):
    def get(self, name: ProviderName) -> object: ...


@dataclass
class ReconciliationReport:
    checked: int = 0
    matched: int = 0
    corrected: int = 0
    skipped: int = 0
    failed: int = 0
    outstanding_exposure_minor: int = 0
    items: list[dict[str, object]] = field(default_factory=list)


class ReconcileOpenPayments:
    """Compare open payment intents with provider status; optionally settle gaps."""

    def __init__(
        self,
        *,
        intents: SqlAlchemyPaymentIntentRepository,
        resolver: ProviderResolverProtocol,
        settler: PaymentSettler | None = None,
        apply_corrections: bool = True,
    ) -> None:
        self._intents = intents
        self._resolver = resolver
        self._settler = settler
        self._apply_corrections = apply_corrections

    async def execute(self, *, limit: int = 100) -> ReconciliationReport:
        report = ReconciliationReport()
        open_intents = await self._intents.list_open(limit=limit)
        for intent in open_intents:
            report.checked += 1
            try:
                classification, provider_status = await self._classify(intent)
            except Exception as exc:
                report.failed += 1
                report.items.append(
                    {
                        "payment_intent_id": str(intent.id),
                        "class": ReconciliationClass.FAILED.value,
                        "error": str(exc),
                    }
                )
                continue

            item: dict[str, object] = {
                "payment_intent_id": str(intent.id),
                "class": classification.value,
                "status": intent.status.value,
                "amount_minor": intent.amount_minor,
            }

            if (
                self._apply_corrections
                and self._settler is not None
                and classification == ReconciliationClass.MISSING_CALLBACK
                and intent.external_payment_id
            ):
                locked = await self._intents.get_by_external_id_for_update(
                    provider=intent.provider,
                    external_payment_id=intent.external_payment_id,
                )
                if locked is not None:
                    if provider_status == ProviderPaymentStatus.SUCCEEDED:
                        await self._settler.settle_intent(locked)
                        report.corrected += 1
                        item["class"] = ReconciliationClass.CORRECTED.value
                        report.items.append(item)
                        continue
                    if provider_status in {
                        ProviderPaymentStatus.FAILED,
                        ProviderPaymentStatus.DECLINED,
                    }:
                        await self._settler.fail_intent(locked)
                        report.corrected += 1
                        item["class"] = ReconciliationClass.CORRECTED.value
                        report.items.append(item)
                        continue

            report.items.append(item)
            if classification == ReconciliationClass.MATCH:
                report.matched += 1
            elif classification in {
                ReconciliationClass.DELAYED,
                ReconciliationClass.MISSING_CALLBACK,
            }:
                report.skipped += 1
                report.outstanding_exposure_minor += intent.amount_minor
            elif classification == ReconciliationClass.AMOUNT_MISMATCH:
                report.failed += 1
                report.outstanding_exposure_minor += intent.amount_minor
            else:
                report.skipped += 1
                report.outstanding_exposure_minor += intent.amount_minor
        return report

    async def _classify(
        self,
        intent: PaymentIntent,
    ) -> tuple[ReconciliationClass, ProviderPaymentStatus | None]:
        if not intent.external_payment_id:
            return ReconciliationClass.INTERNAL_ONLY, None
        provider = self._resolver.get(intent.provider)
        result = await provider.get_payment(intent.external_payment_id)  # type: ignore[attr-defined]
        if result.amount_minor != intent.amount_minor:
            return ReconciliationClass.AMOUNT_MISMATCH, result.status
        if result.status == ProviderPaymentStatus.SUCCEEDED:
            if intent.status in {
                PaymentIntentStatus.SUBMITTED,
                PaymentIntentStatus.PENDING,
                PaymentIntentStatus.HELD,
            }:
                return ReconciliationClass.MISSING_CALLBACK, result.status
            return ReconciliationClass.MATCH, result.status
        if result.status == ProviderPaymentStatus.PENDING:
            return ReconciliationClass.DELAYED, result.status
        if result.status in {ProviderPaymentStatus.FAILED, ProviderPaymentStatus.DECLINED}:
            if intent.status != PaymentIntentStatus.FAILED:
                return ReconciliationClass.MISSING_CALLBACK, result.status
            return ReconciliationClass.MATCH, result.status
        return ReconciliationClass.DELAYED, result.status
