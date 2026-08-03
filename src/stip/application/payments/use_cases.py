"""Payment intent submission."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from stip.application.ledger.holds import HoldCommand, PlaceHold
from stip.application.ledger.ports import AuditRepository
from stip.application.messaging.ports import OutboxRepository
from stip.application.providers.use_cases import ProviderResolver
from stip.application.wallets.ports import WalletRepository
from stip.domain.audit.audit_log import AuditLog
from stip.domain.events.models import DomainEvent, DomainEventType
from stip.domain.exceptions import NotFoundError, ValidationError
from stip.domain.payments.intent import PaymentIntent, PaymentIntentStatus
from stip.domain.providers.models import (
    ProviderName,
    ProviderPaymentRequest,
    ProviderPaymentStatus,
)
from stip.domain.wallets.value_objects import normalize_currency
from stip.infrastructure.persistence.hold_repository import SqlAlchemyPaymentIntentRepository


@dataclass(frozen=True, slots=True)
class SubmitPaymentIntentCommand:
    wallet_id: UUID
    actor_id: UUID
    provider: ProviderName
    amount_minor: int
    currency: str
    reference: str
    idempotency_key: str
    metadata: dict[str, str]
    place_hold: bool = True
    correlation_id: UUID | None = None


class SubmitPaymentIntent:
    """Create a payment intent, optionally hold funds, and submit to a provider."""

    def __init__(
        self,
        *,
        wallets: WalletRepository,
        intents: SqlAlchemyPaymentIntentRepository,
        holds: PlaceHold,
        resolver: ProviderResolver,
        audits: AuditRepository,
        outbox: OutboxRepository,
    ) -> None:
        self._wallets = wallets
        self._intents = intents
        self._holds = holds
        self._resolver = resolver
        self._audits = audits
        self._outbox = outbox

    async def execute(self, command: SubmitPaymentIntentCommand) -> PaymentIntent:
        wallet = await self._wallets.get_by_id(command.wallet_id)
        if wallet is None:
            msg = f"wallet {command.wallet_id} not found"
            raise NotFoundError(msg)
        currency = normalize_currency(command.currency)
        if wallet.currency != currency:
            msg = "payment currency must match wallet currency"
            raise ValidationError(msg)

        intent = PaymentIntent.create(
            wallet_id=command.wallet_id,
            provider=command.provider,
            amount_minor=command.amount_minor,
            currency=currency,
            actor_id=command.actor_id,
            reference=command.reference,
            correlation_id=command.correlation_id,
        )
        hold_id: UUID | None = None
        if command.place_hold:
            hold_result = await self._holds.execute(
                HoldCommand(
                    wallet_id=command.wallet_id,
                    actor_id=command.actor_id,
                    amount_minor=command.amount_minor,
                    idempotency_key=f"{command.idempotency_key}:hold",
                    correlation_id=intent.correlation_id,
                )
            )
            hold_id = hold_result.id
            intent = intent.transition(PaymentIntentStatus.HELD, hold_id=hold_id)

        provider = self._resolver.get(command.provider)
        payment = await provider.create_payment(
            ProviderPaymentRequest(
                amount_minor=command.amount_minor,
                currency=currency,
                reference=command.reference,
                idempotency_key=command.idempotency_key,
                metadata={
                    **command.metadata,
                    "payment_intent_id": str(intent.id),
                    "wallet_id": str(command.wallet_id),
                },
            )
        )
        target = (
            PaymentIntentStatus.PENDING
            if payment.status == ProviderPaymentStatus.PENDING
            else PaymentIntentStatus.SUBMITTED
        )
        intent = intent.transition(
            target,
            external_payment_id=payment.external_id,
            hold_id=hold_id,
        )
        stored = await self._intents.add(intent)
        await self._audits.add(
            AuditLog.create(
                actor_id=command.actor_id,
                action="payment.submit",
                resource_type="payment_intent",
                resource_id=stored.id,
                wallet_id=command.wallet_id,
                correlation_id=stored.correlation_id,
                after_state={
                    "status": stored.status.value,
                    "external_payment_id": stored.external_payment_id,
                    "hold_id": str(stored.hold_id) if stored.hold_id else None,
                },
            )
        )
        await self._outbox.add_many(
            [
                DomainEvent(
                    event_id=uuid4(),
                    event_type=DomainEventType.TRANSACTION_CREATED,
                    aggregate_type="payment_intent",
                    aggregate_id=stored.id,
                    occurred_at=stored.updated_at,
                    correlation_id=stored.correlation_id,
                    causation_id=None,
                    payload={
                        "payment_intent_id": str(stored.id),
                        "wallet_id": str(stored.wallet_id),
                        "amount_minor": stored.amount_minor,
                        "status": stored.status.value,
                        "provider": stored.provider.value,
                    },
                )
            ]
        )
        return stored
