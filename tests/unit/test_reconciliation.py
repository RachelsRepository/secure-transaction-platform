"""Unit tests for reconciliation classification and correction."""

from uuid import uuid4

import pytest

from stip.application.reconciliation.service import ReconcileOpenPayments, ReconciliationClass
from stip.domain.payments.intent import PaymentIntent, PaymentIntentStatus
from stip.domain.providers.models import (
    ProviderName,
    ProviderPaymentResult,
    ProviderPaymentStatus,
)


class FakeIntents:
    def __init__(self, items: list[PaymentIntent]) -> None:
        self._items = items

    async def list_open(self, *, limit: int = 100) -> list[PaymentIntent]:
        return self._items[:limit]

    async def get_by_external_id_for_update(
        self,
        *,
        provider: ProviderName,
        external_payment_id: str,
    ) -> PaymentIntent | None:
        for item in self._items:
            if item.provider == provider and item.external_payment_id == external_payment_id:
                return item
        return None


class FakeProvider:
    def __init__(self, result: ProviderPaymentResult) -> None:
        self._result = result

    async def get_payment(self, external_id: str) -> ProviderPaymentResult:
        return self._result


class FakeResolver:
    def __init__(self, provider: FakeProvider) -> None:
        self._provider = provider

    def get(self, name: ProviderName) -> FakeProvider:
        _ = name
        return self._provider


class FakeSettler:
    def __init__(self) -> None:
        self.settled: list[PaymentIntent] = []
        self.failed: list[PaymentIntent] = []

    async def settle_intent(self, intent: PaymentIntent) -> None:
        self.settled.append(intent)

    async def fail_intent(self, intent: PaymentIntent) -> None:
        self.failed.append(intent)


@pytest.mark.asyncio
async def test_reconcile_missing_callback_classifies_without_settler() -> None:
    intent = PaymentIntent.create(
        wallet_id=uuid4(),
        provider=ProviderName.NEXUSPAY,
        amount_minor=100,
        currency="USD",
        actor_id=uuid4(),
        reference="r1",
    ).transition(PaymentIntentStatus.SUBMITTED, external_payment_id="ext-1")
    provider = FakeProvider(
        ProviderPaymentResult(
            provider=ProviderName.NEXUSPAY,
            external_id="ext-1",
            status=ProviderPaymentStatus.SUCCEEDED,
            amount_minor=100,
            currency="USD",
            reference="r1",
            raw={},
        )
    )
    service = ReconcileOpenPayments(
        intents=FakeIntents([intent]),  # type: ignore[arg-type]
        resolver=FakeResolver(provider),
        settler=None,
        apply_corrections=False,
    )
    report = await service.execute()
    assert report.checked == 1
    assert report.items[0]["class"] == ReconciliationClass.MISSING_CALLBACK.value


@pytest.mark.asyncio
async def test_reconcile_corrects_missing_callback() -> None:
    intent = PaymentIntent.create(
        wallet_id=uuid4(),
        provider=ProviderName.NEXUSPAY,
        amount_minor=100,
        currency="USD",
        actor_id=uuid4(),
        reference="r2",
    ).transition(PaymentIntentStatus.SUBMITTED, external_payment_id="ext-2")
    provider = FakeProvider(
        ProviderPaymentResult(
            provider=ProviderName.NEXUSPAY,
            external_id="ext-2",
            status=ProviderPaymentStatus.SUCCEEDED,
            amount_minor=100,
            currency="USD",
            reference="r2",
            raw={},
        )
    )
    settler = FakeSettler()
    service = ReconcileOpenPayments(
        intents=FakeIntents([intent]),  # type: ignore[arg-type]
        resolver=FakeResolver(provider),
        settler=settler,
        apply_corrections=True,
    )
    report = await service.execute()
    assert report.corrected == 1
    assert report.items[0]["class"] == ReconciliationClass.CORRECTED.value
    assert len(settler.settled) == 1
