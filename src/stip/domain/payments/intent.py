"""Payment intent lifecycle (provider-linked transactions)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from stip.domain.exceptions import ConflictError, ValidationError
from stip.domain.money import ensure_bounded_positive_amount
from stip.domain.providers.models import ProviderName
from stip.domain.wallets.value_objects import normalize_currency


class PaymentIntentStatus(StrEnum):
    CREATED = "created"
    AUTHORIZED = "authorized"
    HELD = "held"
    SUBMITTED = "submitted"
    PENDING = "pending"
    SETTLED = "settled"
    FAILED = "failed"
    CANCELLED = "cancelled"
    REVERSED = "reversed"
    REFUNDED = "refunded"


_TRANSITIONS: dict[PaymentIntentStatus, frozenset[PaymentIntentStatus]] = {
    PaymentIntentStatus.CREATED: frozenset(
        {
            PaymentIntentStatus.AUTHORIZED,
            PaymentIntentStatus.HELD,
            PaymentIntentStatus.SUBMITTED,
            PaymentIntentStatus.CANCELLED,
        }
    ),
    PaymentIntentStatus.AUTHORIZED: frozenset(
        {
            PaymentIntentStatus.HELD,
            PaymentIntentStatus.SUBMITTED,
            PaymentIntentStatus.CANCELLED,
        }
    ),
    PaymentIntentStatus.HELD: frozenset(
        {
            PaymentIntentStatus.SUBMITTED,
            PaymentIntentStatus.PENDING,
            PaymentIntentStatus.SETTLED,
            PaymentIntentStatus.FAILED,
            PaymentIntentStatus.CANCELLED,
        }
    ),
    PaymentIntentStatus.SUBMITTED: frozenset(
        {
            PaymentIntentStatus.PENDING,
            PaymentIntentStatus.SETTLED,
            PaymentIntentStatus.FAILED,
            PaymentIntentStatus.CANCELLED,
        }
    ),
    PaymentIntentStatus.PENDING: frozenset(
        {
            PaymentIntentStatus.SETTLED,
            PaymentIntentStatus.FAILED,
            PaymentIntentStatus.CANCELLED,
        }
    ),
    PaymentIntentStatus.SETTLED: frozenset(
        {
            PaymentIntentStatus.REVERSED,
            PaymentIntentStatus.REFUNDED,
        }
    ),
    PaymentIntentStatus.FAILED: frozenset(),
    PaymentIntentStatus.CANCELLED: frozenset(),
    PaymentIntentStatus.REVERSED: frozenset(),
    PaymentIntentStatus.REFUNDED: frozenset(),
}


@dataclass(frozen=True, slots=True)
class PaymentIntent:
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

    @classmethod
    def create(
        cls,
        *,
        wallet_id: UUID,
        provider: ProviderName,
        amount_minor: int,
        currency: str,
        actor_id: UUID,
        reference: str,
        correlation_id: UUID | None = None,
        hold_id: UUID | None = None,
        intent_id: UUID | None = None,
        now: datetime | None = None,
    ) -> PaymentIntent:
        ensure_bounded_positive_amount(amount_minor)
        if not reference.strip():
            msg = "reference must not be empty"
            raise ValidationError(msg)
        timestamp = now or datetime.now(UTC)
        return cls(
            id=intent_id or uuid4(),
            wallet_id=wallet_id,
            provider=provider,
            external_payment_id=None,
            amount_minor=amount_minor,
            currency=normalize_currency(currency),
            status=PaymentIntentStatus.CREATED,
            hold_id=hold_id,
            ledger_entry_id=None,
            actor_id=actor_id,
            correlation_id=correlation_id or uuid4(),
            reference=reference.strip(),
            created_at=timestamp,
            updated_at=timestamp,
        )

    def transition(
        self,
        new_status: PaymentIntentStatus,
        *,
        external_payment_id: str | None = None,
        hold_id: UUID | None = None,
        ledger_entry_id: UUID | None = None,
        now: datetime | None = None,
    ) -> PaymentIntent:
        if new_status == self.status:
            return self
        allowed = _TRANSITIONS[self.status]
        if new_status not in allowed:
            msg = f"cannot transition payment intent from {self.status} to {new_status}"
            raise ConflictError(msg)
        return replace(
            self,
            status=new_status,
            external_payment_id=(
                external_payment_id if external_payment_id is not None else self.external_payment_id
            ),
            hold_id=hold_id if hold_id is not None else self.hold_id,
            ledger_entry_id=(
                ledger_entry_id if ledger_entry_id is not None else self.ledger_entry_id
            ),
            updated_at=now or datetime.now(UTC),
        )

    def __post_init__(self) -> None:
        object.__setattr__(self, "currency", normalize_currency(self.currency))
        if self.amount_minor <= 0:
            msg = "amount_minor must be greater than 0"
            raise ValidationError(msg)
