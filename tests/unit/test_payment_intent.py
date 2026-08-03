"""Unit tests for payment intent state machine."""

from uuid import uuid4

import pytest

from stip.domain.exceptions import ConflictError
from stip.domain.payments.intent import PaymentIntent, PaymentIntentStatus
from stip.domain.providers.models import ProviderName


def test_payment_intent_happy_path_transitions() -> None:
    intent = PaymentIntent.create(
        wallet_id=uuid4(),
        provider=ProviderName.NEXUSPAY,
        amount_minor=100,
        currency="usd",
        actor_id=uuid4(),
        reference="ref-1",
    )
    intent = intent.transition(PaymentIntentStatus.HELD, hold_id=uuid4())
    intent = intent.transition(
        PaymentIntentStatus.PENDING,
        external_payment_id="ext-1",
    )
    intent = intent.transition(PaymentIntentStatus.SETTLED)
    intent = intent.transition(PaymentIntentStatus.REFUNDED)
    assert intent.status == PaymentIntentStatus.REFUNDED


def test_terminal_state_cannot_regress() -> None:
    intent = PaymentIntent.create(
        wallet_id=uuid4(),
        provider=ProviderName.NEXUSPAY,
        amount_minor=100,
        currency="USD",
        actor_id=uuid4(),
        reference="ref-2",
    )
    intent = intent.transition(PaymentIntentStatus.SUBMITTED, external_payment_id="x")
    intent = intent.transition(PaymentIntentStatus.FAILED)
    with pytest.raises(ConflictError):
        intent.transition(PaymentIntentStatus.SETTLED)
