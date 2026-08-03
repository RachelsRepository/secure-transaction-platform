"""Wallet-to-wallet transfer use case with deadlock-safe locking."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from stip.application.ledger.dto import TransactionResult
from stip.application.ledger.idempotency import (
    build_request_hash,
    canonicalize_idempotency_key,
    posting_fingerprint,
)
from stip.application.ledger.journal_builder import JournalBuilder
from stip.application.ledger.ports import (
    AuditRepository,
    IdempotencyRecord,
    IdempotencyRepository,
    LedgerRepository,
)
from stip.application.ledger.use_cases import _entry_state, _result_from_payload, _wallet_state
from stip.application.messaging.ports import OutboxRepository
from stip.application.wallets.ports import WalletRepository
from stip.domain.audit.audit_log import AuditAction, AuditLog, AuditResourceType
from stip.domain.events.models import events_for_ledger_entry
from stip.domain.exceptions import ConflictError, NotFoundError, ValidationError
from stip.domain.ledger.posting import LedgerPoster


@dataclass(frozen=True, slots=True)
class TransferCommand:
    source_wallet_id: UUID
    destination_wallet_id: UUID
    actor_id: UUID
    amount_minor: int
    idempotency_key: str
    correlation_id: UUID | None = None
    description: str | None = None


@dataclass(frozen=True, slots=True)
class TransferResult:
    debit: TransactionResult
    credit: TransactionResult


class TransferFunds:
    def __init__(
        self,
        *,
        wallets: WalletRepository,
        ledger: LedgerRepository,
        idempotency: IdempotencyRepository,
        audits: AuditRepository,
        outbox: OutboxRepository,
        journals: JournalBuilder | None = None,
        poster: LedgerPoster | None = None,
    ) -> None:
        self._wallets = wallets
        self._ledger = ledger
        self._idempotency = idempotency
        self._audits = audits
        self._outbox = outbox
        self._journals = journals
        self._poster = poster or LedgerPoster()

    async def execute(self, command: TransferCommand) -> TransferResult:
        if command.source_wallet_id == command.destination_wallet_id:
            msg = "source and destination wallets must differ"
            raise ValidationError(msg)

        key = canonicalize_idempotency_key(command.idempotency_key)
        fingerprint = posting_fingerprint(
            operation="transfer",
            wallet_id=command.source_wallet_id,
            actor_id=command.actor_id,
            amount_minor=command.amount_minor,
            related_transaction_id=command.destination_wallet_id,
            description=command.description,
        )
        request_hash = build_request_hash(fingerprint)
        existing = await self._idempotency.get(actor_id=command.actor_id, idempotency_key=key)
        if existing is not None:
            if existing.request_hash != request_hash:
                msg = "idempotency key was reused with a different request payload"
                raise ConflictError(msg)
            payload = existing.response_payload
            return TransferResult(
                debit=_result_from_payload(payload["debit"]),
                credit=_result_from_payload(payload["credit"]),
            )

        # Lock in deterministic UUID order to avoid deadlocks.
        first_id, second_id = sorted(
            [command.source_wallet_id, command.destination_wallet_id],
            key=str,
        )
        first = await self._wallets.get_by_id_for_update(first_id)
        second = await self._wallets.get_by_id_for_update(second_id)
        if first is None or second is None:
            msg = "source or destination wallet not found"
            raise NotFoundError(msg)
        source = first if first.id == command.source_wallet_id else second
        destination = second if second.id == command.destination_wallet_id else first

        if source.currency != destination.currency:
            msg = "cross-currency transfers are not supported"
            raise ValidationError(msg)

        correlation_id = command.correlation_id or uuid4()
        debit_posting = self._poster.debit(
            source,
            amount_minor=command.amount_minor,
            actor_id=command.actor_id,
            correlation_id=correlation_id,
            description=command.description,
        )
        credit_posting = self._poster.credit(
            destination,
            amount_minor=command.amount_minor,
            actor_id=command.actor_id,
            correlation_id=correlation_id,
            description=command.description,
        )

        stored_debit = await self._ledger.add(debit_posting.entry)
        stored_credit = await self._ledger.add(credit_posting.entry)
        await self._wallets.save(debit_posting.wallet)
        await self._wallets.save(credit_posting.wallet)

        if self._journals is not None:
            await self._journals.record_for_entry(
                wallet=debit_posting.wallet,
                entry=stored_debit,
                counterparty_wallet=credit_posting.wallet,
            )

        debit_result = TransactionResult.from_entry(
            stored_debit,
            available_balance_minor=debit_posting.wallet.available_balance_minor,
            pending_balance_minor=debit_posting.wallet.pending_balance_minor,
        )
        credit_result = TransactionResult.from_entry(
            stored_credit,
            available_balance_minor=credit_posting.wallet.available_balance_minor,
            pending_balance_minor=credit_posting.wallet.pending_balance_minor,
        )

        await self._idempotency.create(
            IdempotencyRecord(
                actor_id=command.actor_id,
                idempotency_key=key,
                request_hash=request_hash,
                transaction_id=stored_debit.id,
                response_payload={
                    "debit": debit_result.to_payload(),
                    "credit": credit_result.to_payload(),
                },
            )
        )
        await self._audits.add(
            AuditLog.create(
                actor_id=command.actor_id,
                action=AuditAction.LEDGER_TRANSFER,
                resource_type=AuditResourceType.LEDGER_ENTRY,
                resource_id=stored_debit.id,
                wallet_id=source.id,
                correlation_id=correlation_id,
                before_state={
                    "source": _wallet_state(source),
                    "destination": _wallet_state(destination),
                },
                after_state={
                    "source": _wallet_state(debit_posting.wallet),
                    "destination": _wallet_state(credit_posting.wallet),
                    "debit": _entry_state(stored_debit),
                    "credit": _entry_state(stored_credit),
                },
            )
        )
        await self._outbox.add_many(
            [
                *events_for_ledger_entry(stored_debit),
                *events_for_ledger_entry(stored_credit),
            ]
        )
        return TransferResult(debit=debit_result, credit=credit_result)
