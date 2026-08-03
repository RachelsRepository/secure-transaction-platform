"""Use cases for outbound provider calls and inbound callbacks."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID, uuid4

from stip.application.ledger.holds import CaptureHold, HoldMutationCommand
from stip.application.ledger.journal_builder import JournalBuilder
from stip.application.ledger.ports import AuditRepository, LedgerRepository
from stip.application.messaging.ports import OutboxRepository
from stip.application.providers.callback_ports import ProviderCallbackRepository
from stip.application.providers.ports import PaymentProvider
from stip.application.wallets.ports import WalletRepository
from stip.domain.audit.audit_log import AuditAction, AuditLog
from stip.domain.events.models import DomainEvent, DomainEventType
from stip.domain.exceptions import ConflictError, NotFoundError, ValidationError
from stip.domain.ledger.entry import LedgerEntry
from stip.domain.ledger.posting import LedgerPoster
from stip.domain.payments.intent import PaymentIntent, PaymentIntentStatus
from stip.domain.providers.models import (
    ProcessedCallback,
    ProviderCallbackEvent,
    ProviderEventType,
    ProviderName,
    ProviderPaymentRequest,
    ProviderPaymentResult,
)
from stip.infrastructure.persistence.hold_repository import (
    SqlAlchemyHoldRepository,
    SqlAlchemyPaymentIntentRepository,
)


@dataclass(frozen=True, slots=True)
class CreateProviderPaymentCommand:
    provider: ProviderName
    amount_minor: int
    currency: str
    reference: str
    idempotency_key: str
    metadata: dict[str, str]


@dataclass(frozen=True, slots=True)
class ProcessProviderCallbackCommand:
    provider: ProviderName
    headers: dict[str, str]
    body: bytes


class ProviderResolver:
    """Content-based router / catalog: resolve a ``PaymentProvider`` by ``ProviderName``."""

    def __init__(self, providers: Mapping[ProviderName, PaymentProvider]) -> None:
        self._providers = dict(providers)

    def get(self, name: ProviderName) -> PaymentProvider:
        provider = self._providers.get(name)
        if provider is None:
            msg = f"unknown provider: {name}"
            raise NotFoundError(msg)
        return provider

    def names(self) -> list[ProviderName]:
        return sorted(self._providers.keys(), key=lambda item: item.value)


class CreateProviderPayment:
    def __init__(self, resolver: ProviderResolver) -> None:
        self._resolver = resolver

    async def execute(self, command: CreateProviderPaymentCommand) -> ProviderPaymentResult:
        provider = self._resolver.get(command.provider)
        request = ProviderPaymentRequest(
            amount_minor=command.amount_minor,
            currency=command.currency,
            reference=command.reference,
            idempotency_key=command.idempotency_key,
            metadata=command.metadata,
        )
        return await provider.create_payment(request)


class GetProviderPayment:
    def __init__(self, resolver: ProviderResolver) -> None:
        self._resolver = resolver

    async def execute(self, *, provider: ProviderName, external_id: str) -> ProviderPaymentResult:
        if not external_id.strip():
            msg = "external_id must not be empty"
            raise ValidationError(msg)
        return await self._resolver.get(provider).get_payment(external_id)


class ProcessProviderCallback:
    """Idempotent receiver that settles linked payment intents when present."""

    def __init__(
        self,
        resolver: ProviderResolver,
        callbacks: ProviderCallbackRepository,
        *,
        intents: SqlAlchemyPaymentIntentRepository | None = None,
        wallets: WalletRepository | None = None,
        hold_repo: SqlAlchemyHoldRepository | None = None,
        capture: CaptureHold | None = None,
        ledger: LedgerRepository | None = None,
        journals: JournalBuilder | None = None,
        audits: AuditRepository | None = None,
        outbox: OutboxRepository | None = None,
        poster: LedgerPoster | None = None,
    ) -> None:
        self._resolver = resolver
        self._callbacks = callbacks
        self._intents = intents
        self._wallets = wallets
        self._hold_repo = hold_repo
        self._capture = capture
        self._ledger = ledger
        self._journals = journals
        self._audits = audits
        self._outbox = outbox
        self._poster = poster or LedgerPoster()

    async def execute(self, command: ProcessProviderCallbackCommand) -> ProcessedCallback:
        provider = self._resolver.get(command.provider)
        if not provider.verify_callback(headers=command.headers, body=command.body):
            msg = "invalid provider callback signature"
            raise ValidationError(msg)

        event = provider.parse_callback(headers=command.headers, body=command.body)
        existing = await self._callbacks.get_by_event_id(
            provider=command.provider,
            event_id=event.event_id,
        )
        if existing is not None:
            if self._intents is not None:
                await self._apply_settlement(provider=command.provider, event=event)
            return ProcessedCallback.create(
                provider=command.provider,
                event=event,
                duplicate=True,
                processed_id=existing.id,
                now=existing.processed_at,
            )

        if self._intents is not None:
            await self._apply_settlement(provider=command.provider, event=event)

        record = ProcessedCallback.create(
            provider=command.provider,
            event=event,
            duplicate=False,
        )
        return await self._callbacks.add(record)

    async def _apply_settlement(
        self,
        *,
        provider: ProviderName,
        event: ProviderCallbackEvent,
    ) -> None:
        if self._intents is None:
            return
        intent = await self._intents.get_by_external_id_for_update(
            provider=provider,
            external_payment_id=event.external_payment_id,
        )
        if intent is None:
            return

        if event.event_type == ProviderEventType.PAYMENT_SUCCEEDED:
            await self.settle_intent(intent)
        elif event.event_type in {
            ProviderEventType.PAYMENT_FAILED,
            ProviderEventType.PAYMENT_DECLINED,
        }:
            await self.fail_intent(intent)
        elif event.event_type == ProviderEventType.REFUND_SUCCEEDED:
            await self._refund(intent)

    async def settle_intent(self, intent: PaymentIntent) -> None:
        await self._settle(intent)

    async def fail_intent(self, intent: PaymentIntent) -> None:
        await self._fail(intent)

    async def _settle(self, intent: PaymentIntent) -> None:
        if self._intents is None:
            return
        if intent.status in {
            PaymentIntentStatus.SETTLED,
            PaymentIntentStatus.REFUNDED,
            PaymentIntentStatus.REVERSED,
        }:
            return

        ledger_entry_id: UUID | None = intent.ledger_entry_id
        if intent.hold_id is not None and self._capture is not None:
            await self._capture.execute(
                HoldMutationCommand(
                    hold_id=intent.hold_id,
                    actor_id=intent.actor_id,
                    amount_minor=None,
                    idempotency_key=f"callback-settle:{intent.id}",
                    description=f"settle {intent.reference}",
                )
            )
        elif self._wallets is not None and self._journals is not None and self._ledger is not None:
            wallet = await self._wallets.get_by_id_for_update(intent.wallet_id)
            if wallet is None:
                msg = f"wallet {intent.wallet_id} not found"
                raise NotFoundError(msg)
            posting = self._poster.debit(
                wallet,
                amount_minor=intent.amount_minor,
                actor_id=intent.actor_id,
                correlation_id=intent.correlation_id,
                description=f"settle {intent.reference}",
            )
            stored_entry = await self._ledger.add(posting.entry)
            await self._wallets.save(posting.wallet)
            await self._journals.record_for_entry(wallet=posting.wallet, entry=stored_entry)
            ledger_entry_id = stored_entry.id

        updated = intent.transition(
            PaymentIntentStatus.SETTLED,
            ledger_entry_id=ledger_entry_id,
        )
        await self._intents.save(updated)
        await self._emit_settled(updated)

    async def _fail(self, intent: PaymentIntent) -> None:
        if self._intents is None:
            return
        if intent.status in {
            PaymentIntentStatus.FAILED,
            PaymentIntentStatus.CANCELLED,
            PaymentIntentStatus.SETTLED,
        }:
            return

        if (
            intent.hold_id is not None
            and self._hold_repo is not None
            and self._wallets is not None
            and self._journals is not None
        ):
            hold = await self._hold_repo.get_by_id_for_update(intent.hold_id)
            if hold is not None and hold.remaining_minor > 0:
                wallet = await self._wallets.get_by_id_for_update(intent.wallet_id)
                if wallet is None:
                    msg = f"wallet {intent.wallet_id} not found"
                    raise NotFoundError(msg)
                release_amount = hold.remaining_minor
                updated_hold = hold.release(release_amount)
                updated_wallet = self._poster.release_hold(wallet, amount_minor=release_amount)
                await self._hold_repo.save(updated_hold)
                await self._wallets.save(updated_wallet)
                await self._journals.record_hold_release(
                    wallet=updated_wallet,
                    transaction_id=uuid4(),
                    amount_minor=release_amount,
                    description=f"fail-release {intent.reference}",
                )

        updated = intent.transition(PaymentIntentStatus.FAILED)
        await self._intents.save(updated)
        if self._outbox is not None:
            await self._outbox.add_many(
                [
                    DomainEvent(
                        event_id=uuid4(),
                        event_type=DomainEventType.TRANSACTION_COMPLETED,
                        aggregate_type="payment_intent",
                        aggregate_id=updated.id,
                        occurred_at=updated.updated_at,
                        correlation_id=updated.correlation_id,
                        causation_id=None,
                        payload={
                            "payment_intent_id": str(updated.id),
                            "status": updated.status.value,
                        },
                    )
                ]
            )

    async def _refund(self, intent: PaymentIntent) -> None:
        if self._intents is None:
            return
        if intent.status == PaymentIntentStatus.REFUNDED:
            return
        if intent.status != PaymentIntentStatus.SETTLED:
            msg = f"cannot refund payment intent in status {intent.status}"
            raise ConflictError(msg)
        if self._wallets is None or self._ledger is None or self._journals is None:
            return

        wallet = await self._wallets.get_by_id_for_update(intent.wallet_id)
        if wallet is None:
            msg = f"wallet {intent.wallet_id} not found"
            raise NotFoundError(msg)

        original: LedgerEntry | None = None
        if intent.ledger_entry_id is not None:
            original = await self._ledger.get_by_id(intent.ledger_entry_id)

        if original is None:
            posting = self._poster.credit(
                wallet,
                amount_minor=intent.amount_minor,
                actor_id=intent.actor_id,
                correlation_id=intent.correlation_id,
                description=f"refund {intent.reference}",
            )
            stored = await self._ledger.add(posting.entry)
            await self._wallets.save(posting.wallet)
            await self._journals.record_for_entry(wallet=posting.wallet, entry=stored)
        else:
            posting = self._poster.refund(
                wallet,
                original=original,
                amount_minor=intent.amount_minor,
                already_refunded_minor=0,
                actor_id=intent.actor_id,
                correlation_id=intent.correlation_id,
                description=f"refund {intent.reference}",
            )
            stored = await self._ledger.add(posting.entry)
            await self._wallets.save(posting.wallet)
            await self._journals.record_for_entry(
                wallet=posting.wallet,
                entry=stored,
                original=original,
            )

        updated = intent.transition(PaymentIntentStatus.REFUNDED, ledger_entry_id=stored.id)
        await self._intents.save(updated)
        if self._outbox is not None:
            await self._outbox.add_many(
                [
                    DomainEvent(
                        event_id=uuid4(),
                        event_type=DomainEventType.REFUND_COMPLETED,
                        aggregate_type="payment_intent",
                        aggregate_id=updated.id,
                        occurred_at=updated.updated_at,
                        correlation_id=updated.correlation_id,
                        causation_id=None,
                        payload={
                            "payment_intent_id": str(updated.id),
                            "status": updated.status.value,
                        },
                    )
                ]
            )

    async def _emit_settled(self, intent: PaymentIntent) -> None:
        if self._audits is not None:
            await self._audits.add(
                AuditLog.create(
                    actor_id=intent.actor_id,
                    action=AuditAction.LEDGER_CAPTURE,
                    resource_type="payment_intent",
                    resource_id=intent.id,
                    wallet_id=intent.wallet_id,
                    correlation_id=intent.correlation_id,
                    after_state={"status": intent.status.value},
                )
            )
        if self._outbox is not None:
            await self._outbox.add_many(
                [
                    DomainEvent(
                        event_id=uuid4(),
                        event_type=DomainEventType.TRANSACTION_COMPLETED,
                        aggregate_type="payment_intent",
                        aggregate_id=intent.id,
                        occurred_at=intent.updated_at,
                        correlation_id=intent.correlation_id,
                        causation_id=None,
                        payload={
                            "payment_intent_id": str(intent.id),
                            "status": intent.status.value,
                            "amount_minor": intent.amount_minor,
                        },
                    )
                ]
            )
