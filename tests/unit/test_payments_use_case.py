"""Unit tests for payment intent submission use case."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from stip.application.ledger.holds import HoldCommand, HoldResult
from stip.application.payments.use_cases import SubmitPaymentIntent, SubmitPaymentIntentCommand
from stip.domain.holds.hold import HoldStatus
from stip.domain.payments.intent import PaymentIntentStatus
from stip.domain.providers.models import (
    ProviderName,
    ProviderPaymentRequest,
    ProviderPaymentResult,
    ProviderPaymentStatus,
)
from stip.domain.wallets.wallet import Wallet
from tests.fakes import ledger_stack


class _FakeResolver:
    def __init__(self, result: ProviderPaymentResult) -> None:
        self._result = result
        self.requests: list[ProviderPaymentRequest] = []

    def get(self, _name: ProviderName) -> object:
        parent = self

        class _Provider:
            async def create_payment(
                self,
                request: ProviderPaymentRequest,
            ) -> ProviderPaymentResult:
                parent.requests.append(request)
                return parent._result

        return _Provider()


class _FakeIntents:
    def __init__(self) -> None:
        self.saved: list[object] = []

    async def add(self, intent: object) -> object:
        self.saved.append(intent)
        return intent


class _FakeHolds:
    async def execute(self, command: HoldCommand) -> HoldResult:
        now = datetime.now(UTC)
        hold_id = uuid4()
        return HoldResult(
            id=hold_id,
            wallet_id=command.wallet_id,
            amount_minor=command.amount_minor,
            captured_minor=0,
            released_minor=0,
            remaining_minor=command.amount_minor,
            currency="USD",
            status=HoldStatus.ACTIVE,
            actor_id=command.actor_id,
            correlation_id=uuid4(),
            expires_at=None,
            created_at=now,
            updated_at=now,
        )


@pytest.mark.asyncio
async def test_submit_payment_intent_calls_provider_and_persists() -> None:
    wallets, _ledger, _idem, audits, outbox = ledger_stack()
    wallet = await wallets.add(Wallet.create(owner_id=uuid4(), currency="USD"))
    from dataclasses import replace

    wallet = replace(wallet, available_balance_minor=10_000)
    await wallets.save(wallet)

    resolver = _FakeResolver(
        ProviderPaymentResult(
            provider=ProviderName.NEXUSPAY,
            external_id="nx_unit_1",
            status=ProviderPaymentStatus.PENDING,
            amount_minor=100,
            currency="USD",
            reference="ref-1",
            raw={},
        )
    )
    intents = _FakeIntents()
    use_case = SubmitPaymentIntent(
        wallets=wallets,
        intents=intents,  # type: ignore[arg-type]
        holds=_FakeHolds(),  # type: ignore[arg-type]
        resolver=resolver,  # type: ignore[arg-type]
        audits=audits,
        outbox=outbox,
    )
    result = await use_case.execute(
        SubmitPaymentIntentCommand(
            wallet_id=wallet.id,
            actor_id=uuid4(),
            provider=ProviderName.NEXUSPAY,
            amount_minor=100,
            currency="USD",
            reference="unit-pay",
            idempotency_key="unit-pay-1",
            metadata={"scenario": "settled"},
            place_hold=True,
        )
    )
    assert result.external_payment_id == "nx_unit_1"
    assert result.status in {PaymentIntentStatus.PENDING, PaymentIntentStatus.SUBMITTED}
    assert resolver.requests
    assert intents.saved
