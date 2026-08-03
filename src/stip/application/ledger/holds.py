"""Hold / capture / release use cases."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from stip.application.ledger.idempotency import (
    build_request_hash,
    canonicalize_idempotency_key,
)
from stip.application.ledger.journal_builder import JournalBuilder
from stip.application.ledger.ports import AuditRepository, IdempotencyRecord, IdempotencyRepository
from stip.application.messaging.ports import OutboxRepository
from stip.application.wallets.ports import WalletRepository
from stip.domain.audit.audit_log import AuditAction, AuditLog, AuditResourceType
from stip.domain.events.models import DomainEvent, DomainEventType
from stip.domain.exceptions import ConflictError, NotFoundError, ValidationError
from stip.domain.holds.hold import HoldStatus, WalletHold
from stip.domain.ledger.posting import LedgerPoster
from stip.infrastructure.persistence.hold_repository import SqlAlchemyHoldRepository


@dataclass(frozen=True, slots=True)
class HoldCommand:
    wallet_id: UUID
    actor_id: UUID
    amount_minor: int
    idempotency_key: str
    correlation_id: UUID | None = None
    expires_at: datetime | None = None
    description: str | None = None


@dataclass(frozen=True, slots=True)
class HoldMutationCommand:
    hold_id: UUID
    actor_id: UUID
    amount_minor: int | None
    idempotency_key: str
    description: str | None = None


@dataclass(frozen=True, slots=True)
class HoldResult:
    id: UUID
    wallet_id: UUID
    amount_minor: int
    captured_minor: int
    released_minor: int
    remaining_minor: int
    currency: str
    status: HoldStatus
    actor_id: UUID
    correlation_id: UUID
    expires_at: datetime | None
    created_at: datetime
    updated_at: datetime
    wallet_available_balance_minor: int | None = None
    wallet_pending_balance_minor: int | None = None
    idempotent_replay: bool = False

    def to_payload(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "wallet_id": str(self.wallet_id),
            "amount_minor": self.amount_minor,
            "captured_minor": self.captured_minor,
            "released_minor": self.released_minor,
            "remaining_minor": self.remaining_minor,
            "currency": self.currency,
            "status": self.status.value,
            "actor_id": str(self.actor_id),
            "correlation_id": str(self.correlation_id),
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "wallet_available_balance_minor": self.wallet_available_balance_minor,
            "wallet_pending_balance_minor": self.wallet_pending_balance_minor,
        }

    @classmethod
    def from_hold(
        cls,
        hold: WalletHold,
        *,
        available_balance_minor: int | None = None,
        pending_balance_minor: int | None = None,
        idempotent_replay: bool = False,
    ) -> HoldResult:
        return cls(
            id=hold.id,
            wallet_id=hold.wallet_id,
            amount_minor=hold.amount_minor,
            captured_minor=hold.captured_minor,
            released_minor=hold.released_minor,
            remaining_minor=hold.remaining_minor,
            currency=hold.currency,
            status=hold.status,
            actor_id=hold.actor_id,
            correlation_id=hold.correlation_id,
            expires_at=hold.expires_at,
            created_at=hold.created_at,
            updated_at=hold.updated_at,
            wallet_available_balance_minor=available_balance_minor,
            wallet_pending_balance_minor=pending_balance_minor,
            idempotent_replay=idempotent_replay,
        )

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> HoldResult:
        expires = payload.get("expires_at")
        return cls(
            id=UUID(payload["id"]),
            wallet_id=UUID(payload["wallet_id"]),
            amount_minor=int(payload["amount_minor"]),
            captured_minor=int(payload["captured_minor"]),
            released_minor=int(payload["released_minor"]),
            remaining_minor=int(payload["remaining_minor"]),
            currency=payload["currency"],
            status=HoldStatus(payload["status"]),
            actor_id=UUID(payload["actor_id"]),
            correlation_id=UUID(payload["correlation_id"]),
            expires_at=datetime.fromisoformat(expires) if expires else None,
            created_at=datetime.fromisoformat(payload["created_at"]),
            updated_at=datetime.fromisoformat(payload["updated_at"]),
            wallet_available_balance_minor=payload.get("wallet_available_balance_minor"),
            wallet_pending_balance_minor=payload.get("wallet_pending_balance_minor"),
            idempotent_replay=True,
        )


def _hold_event(hold: WalletHold, event_type: DomainEventType) -> DomainEvent:
    return DomainEvent(
        event_id=uuid4(),
        event_type=event_type,
        aggregate_type="wallet_hold",
        aggregate_id=hold.id,
        occurred_at=hold.updated_at,
        correlation_id=hold.correlation_id,
        causation_id=None,
        payload={
            "hold_id": str(hold.id),
            "wallet_id": str(hold.wallet_id),
            "amount_minor": hold.amount_minor,
            "captured_minor": hold.captured_minor,
            "released_minor": hold.released_minor,
            "status": hold.status.value,
            "currency": hold.currency,
        },
    )


class _HoldUseCaseBase:
    def __init__(
        self,
        *,
        wallets: WalletRepository,
        holds: SqlAlchemyHoldRepository,
        idempotency: IdempotencyRepository,
        audits: AuditRepository,
        outbox: OutboxRepository,
        journals: JournalBuilder,
        poster: LedgerPoster | None = None,
    ) -> None:
        self._wallets = wallets
        self._holds = holds
        self._idempotency = idempotency
        self._audits = audits
        self._outbox = outbox
        self._journals = journals
        self._poster = poster or LedgerPoster()

    async def _begin(
        self,
        *,
        actor_id: UUID,
        idempotency_key: str,
        fingerprint: dict[str, Any],
    ) -> tuple[str, str, HoldResult | None]:
        try:
            key = canonicalize_idempotency_key(idempotency_key)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        request_hash = build_request_hash(fingerprint)
        existing = await self._idempotency.get(actor_id=actor_id, idempotency_key=key)
        if existing is not None:
            if existing.request_hash != request_hash:
                msg = "idempotency key was reused with a different request payload"
                raise ConflictError(msg)
            return key, request_hash, HoldResult.from_payload(existing.response_payload)
        return key, request_hash, None


class PlaceHold(_HoldUseCaseBase):
    async def execute(self, command: HoldCommand) -> HoldResult:
        key, request_hash, replay = await self._begin(
            actor_id=command.actor_id,
            idempotency_key=command.idempotency_key,
            fingerprint={
                "operation": "hold.place",
                "wallet_id": str(command.wallet_id),
                "actor_id": str(command.actor_id),
                "amount_minor": command.amount_minor,
                "expires_at": command.expires_at.isoformat() if command.expires_at else None,
                "description": command.description,
            },
        )
        if replay is not None:
            return replay

        wallet = await self._wallets.get_by_id_for_update(command.wallet_id)
        if wallet is None:
            msg = f"wallet {command.wallet_id} not found"
            raise NotFoundError(msg)

        correlation_id = command.correlation_id or uuid4()
        hold = WalletHold.create(
            wallet_id=wallet.id,
            amount_minor=command.amount_minor,
            currency=wallet.currency,
            actor_id=command.actor_id,
            correlation_id=correlation_id,
            expires_at=command.expires_at,
        )
        updated = self._poster.place_hold(wallet, amount_minor=command.amount_minor)
        stored = await self._holds.add(hold)
        await self._wallets.save(updated)
        await self._journals.record_hold(
            wallet=updated,
            transaction_id=stored.id,
            amount_minor=command.amount_minor,
            description=command.description,
        )
        result = HoldResult.from_hold(
            stored,
            available_balance_minor=updated.available_balance_minor,
            pending_balance_minor=updated.pending_balance_minor,
        )
        await self._idempotency.create(
            IdempotencyRecord(
                actor_id=command.actor_id,
                idempotency_key=key,
                request_hash=request_hash,
                transaction_id=stored.id,
                response_payload=result.to_payload(),
            )
        )
        await self._audits.add(
            AuditLog.create(
                actor_id=command.actor_id,
                action=AuditAction.LEDGER_HOLD,
                resource_type=AuditResourceType.LEDGER_ENTRY,
                resource_id=stored.id,
                wallet_id=wallet.id,
                correlation_id=correlation_id,
                before_state={"available": wallet.available_balance_minor},
                after_state={"hold_id": str(stored.id), "amount_minor": command.amount_minor},
            )
        )
        await self._outbox.add_many([_hold_event(stored, DomainEventType.TRANSACTION_CREATED)])
        return result


class CaptureHold(_HoldUseCaseBase):
    async def execute(self, command: HoldMutationCommand) -> HoldResult:
        amount = command.amount_minor
        key, request_hash, replay = await self._begin(
            actor_id=command.actor_id,
            idempotency_key=command.idempotency_key,
            fingerprint={
                "operation": "hold.capture",
                "hold_id": str(command.hold_id),
                "actor_id": str(command.actor_id),
                "amount_minor": amount,
                "description": command.description,
            },
        )
        if replay is not None:
            return replay

        hold = await self._holds.get_by_id_for_update(command.hold_id)
        if hold is None:
            msg = f"hold {command.hold_id} not found"
            raise NotFoundError(msg)
        capture_amount = hold.remaining_minor if amount is None else amount
        updated_hold = hold.capture(capture_amount)

        wallet = await self._wallets.get_by_id_for_update(hold.wallet_id)
        if wallet is None:
            msg = f"wallet {hold.wallet_id} not found"
            raise NotFoundError(msg)
        updated_wallet = self._poster.capture_hold(wallet, amount_minor=capture_amount)
        await self._holds.save(updated_hold)
        await self._wallets.save(updated_wallet)
        await self._journals.record_hold_capture(
            wallet=updated_wallet,
            transaction_id=uuid4(),
            amount_minor=capture_amount,
            description=command.description,
        )
        result = HoldResult.from_hold(
            updated_hold,
            available_balance_minor=updated_wallet.available_balance_minor,
            pending_balance_minor=updated_wallet.pending_balance_minor,
        )
        await self._idempotency.create(
            IdempotencyRecord(
                actor_id=command.actor_id,
                idempotency_key=key,
                request_hash=request_hash,
                transaction_id=updated_hold.id,
                response_payload=result.to_payload(),
            )
        )
        await self._audits.add(
            AuditLog.create(
                actor_id=command.actor_id,
                action=AuditAction.LEDGER_CAPTURE,
                resource_type=AuditResourceType.LEDGER_ENTRY,
                resource_id=updated_hold.id,
                wallet_id=wallet.id,
                correlation_id=updated_hold.correlation_id,
                after_state={
                    "captured_minor": capture_amount,
                    "status": updated_hold.status.value,
                },
            )
        )
        await self._outbox.add_many(
            [_hold_event(updated_hold, DomainEventType.TRANSACTION_COMPLETED)]
        )
        return result


class ReleaseHold(_HoldUseCaseBase):
    async def execute(self, command: HoldMutationCommand) -> HoldResult:
        amount = command.amount_minor
        key, request_hash, replay = await self._begin(
            actor_id=command.actor_id,
            idempotency_key=command.idempotency_key,
            fingerprint={
                "operation": "hold.release",
                "hold_id": str(command.hold_id),
                "actor_id": str(command.actor_id),
                "amount_minor": amount,
                "description": command.description,
            },
        )
        if replay is not None:
            return replay

        hold = await self._holds.get_by_id_for_update(command.hold_id)
        if hold is None:
            msg = f"hold {command.hold_id} not found"
            raise NotFoundError(msg)
        updated_hold = hold.release(amount)
        release_amount = updated_hold.released_minor - hold.released_minor

        wallet = await self._wallets.get_by_id_for_update(hold.wallet_id)
        if wallet is None:
            msg = f"wallet {hold.wallet_id} not found"
            raise NotFoundError(msg)
        updated_wallet = self._poster.release_hold(wallet, amount_minor=release_amount)
        await self._holds.save(updated_hold)
        await self._wallets.save(updated_wallet)
        await self._journals.record_hold_release(
            wallet=updated_wallet,
            transaction_id=uuid4(),
            amount_minor=release_amount,
            description=command.description,
        )
        result = HoldResult.from_hold(
            updated_hold,
            available_balance_minor=updated_wallet.available_balance_minor,
            pending_balance_minor=updated_wallet.pending_balance_minor,
        )
        await self._idempotency.create(
            IdempotencyRecord(
                actor_id=command.actor_id,
                idempotency_key=key,
                request_hash=request_hash,
                transaction_id=updated_hold.id,
                response_payload=result.to_payload(),
            )
        )
        await self._audits.add(
            AuditLog.create(
                actor_id=command.actor_id,
                action=AuditAction.LEDGER_RELEASE,
                resource_type=AuditResourceType.LEDGER_ENTRY,
                resource_id=updated_hold.id,
                wallet_id=wallet.id,
                correlation_id=updated_hold.correlation_id,
                after_state={
                    "released_minor": release_amount,
                    "status": updated_hold.status.value,
                },
            )
        )
        await self._outbox.add_many(
            [_hold_event(updated_hold, DomainEventType.TRANSACTION_COMPLETED)]
        )
        return result
