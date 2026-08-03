"""Ledger posting use cases with idempotency and audit."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from stip.application.ledger.dto import PostTransactionCommand, TransactionResult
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
from stip.application.messaging.ports import OutboxRepository
from stip.application.wallets.ports import WalletRepository
from stip.domain.audit.audit_log import AuditAction, AuditLog, AuditResourceType
from stip.domain.events.models import events_for_ledger_entry
from stip.domain.exceptions import ConflictError, NotFoundError, ValidationError
from stip.domain.ledger.entry import EntryStatus, EntryType, LedgerEntry
from stip.domain.ledger.posting import LedgerPoster
from stip.domain.wallets.wallet import Wallet


def _wallet_state(wallet: Wallet) -> dict[str, Any]:
    return {
        "id": str(wallet.id),
        "available_balance_minor": wallet.available_balance_minor,
        "pending_balance_minor": wallet.pending_balance_minor,
        "status": wallet.status.value,
        "currency": wallet.currency,
    }


def _entry_state(entry: LedgerEntry) -> dict[str, Any]:
    return {
        "id": str(entry.id),
        "entry_type": entry.entry_type.value,
        "status": entry.status.value,
        "amount_minor": entry.amount_minor,
        "related_entry_id": str(entry.related_entry_id) if entry.related_entry_id else None,
    }


def _result_from_payload(payload: dict[str, Any]) -> TransactionResult:
    related = payload.get("related_entry_id")
    return TransactionResult(
        id=UUID(payload["id"]),
        wallet_id=UUID(payload["wallet_id"]),
        entry_type=EntryType(payload["entry_type"]),
        status=EntryStatus(payload["status"]),
        amount_minor=int(payload["amount_minor"]),
        currency=payload["currency"],
        actor_id=UUID(payload["actor_id"]),
        correlation_id=UUID(payload["correlation_id"]),
        related_entry_id=UUID(related) if related else None,
        description=payload.get("description"),
        created_at=datetime.fromisoformat(payload["created_at"]),
        wallet_available_balance_minor=(
            int(payload["wallet_available_balance_minor"])
            if payload.get("wallet_available_balance_minor") is not None
            else None
        ),
        wallet_pending_balance_minor=(
            int(payload["wallet_pending_balance_minor"])
            if payload.get("wallet_pending_balance_minor") is not None
            else None
        ),
        idempotent_replay=True,
    )


class _PostingUseCaseBase:
    def __init__(
        self,
        *,
        wallets: WalletRepository,
        ledger: LedgerRepository,
        idempotency: IdempotencyRepository,
        audits: AuditRepository,
        outbox: OutboxRepository,
        poster: LedgerPoster | None = None,
        journals: JournalBuilder | None = None,
    ) -> None:
        self._wallets = wallets
        self._ledger = ledger
        self._idempotency = idempotency
        self._audits = audits
        self._outbox = outbox
        self._poster = poster or LedgerPoster()
        self._journals = journals

    async def _begin(
        self,
        command: PostTransactionCommand,
        *,
        operation: str,
    ) -> tuple[str, str, TransactionResult | None]:
        try:
            key = canonicalize_idempotency_key(command.idempotency_key)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

        fingerprint = posting_fingerprint(
            operation=operation,
            wallet_id=command.wallet_id,
            actor_id=command.actor_id,
            amount_minor=command.amount_minor,
            related_transaction_id=command.related_transaction_id,
            description=command.description,
        )
        request_hash = build_request_hash(fingerprint)
        existing = await self._idempotency.get(
            actor_id=command.actor_id,
            idempotency_key=key,
        )
        if existing is not None:
            if existing.request_hash != request_hash:
                msg = "idempotency key was reused with a different request payload"
                raise ConflictError(msg)
            return key, request_hash, _result_from_payload(existing.response_payload)
        return key, request_hash, None

    async def _load_wallet(self, wallet_id: UUID) -> Wallet:
        wallet = await self._wallets.get_by_id_for_update(wallet_id)
        if wallet is None:
            msg = f"wallet {wallet_id} not found"
            raise NotFoundError(msg)
        return wallet

    async def _persist_success(
        self,
        *,
        command: PostTransactionCommand,
        idempotency_key: str,
        request_hash: str,
        before: Wallet,
        after: Wallet,
        entry: LedgerEntry,
        original: LedgerEntry | None,
        action: AuditAction,
    ) -> TransactionResult:
        stored_entry = await self._ledger.add(entry)
        if original is not None and original.status == EntryStatus.REVERSED:
            await self._ledger.save(original)
        await self._wallets.save(after)

        result = TransactionResult.from_entry(
            stored_entry,
            available_balance_minor=after.available_balance_minor,
            pending_balance_minor=after.pending_balance_minor,
        )
        await self._idempotency.create(
            IdempotencyRecord(
                actor_id=command.actor_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                transaction_id=stored_entry.id,
                response_payload=result.to_payload(),
            )
        )
        await self._audits.add(
            AuditLog.create(
                actor_id=command.actor_id,
                action=action,
                resource_type=AuditResourceType.LEDGER_ENTRY,
                resource_id=stored_entry.id,
                wallet_id=after.id,
                correlation_id=stored_entry.correlation_id,
                before_state={
                    "wallet": _wallet_state(before),
                    "entry": None,
                },
                after_state={
                    "wallet": _wallet_state(after),
                    "entry": _entry_state(stored_entry),
                },
            )
        )
        if self._journals is not None:
            await self._journals.record_for_entry(
                wallet=after,
                entry=stored_entry,
                original=original,
            )
        await self._outbox.add_many(events_for_ledger_entry(stored_entry))
        return result


class CreditWallet(_PostingUseCaseBase):
    async def execute(self, command: PostTransactionCommand) -> TransactionResult:
        key, request_hash, replay = await self._begin(command, operation="credit")
        if replay is not None:
            return replay
        before = await self._load_wallet(command.wallet_id)
        posting = self._poster.credit(
            before,
            amount_minor=command.amount_minor,
            actor_id=command.actor_id,
            correlation_id=command.correlation_id,
            description=command.description,
        )
        return await self._persist_success(
            command=command,
            idempotency_key=key,
            request_hash=request_hash,
            before=before,
            after=posting.wallet,
            entry=posting.entry,
            original=None,
            action=AuditAction.LEDGER_CREDIT,
        )


class DebitWallet(_PostingUseCaseBase):
    async def execute(self, command: PostTransactionCommand) -> TransactionResult:
        key, request_hash, replay = await self._begin(command, operation="debit")
        if replay is not None:
            return replay
        before = await self._load_wallet(command.wallet_id)
        posting = self._poster.debit(
            before,
            amount_minor=command.amount_minor,
            actor_id=command.actor_id,
            correlation_id=command.correlation_id,
            description=command.description,
        )
        return await self._persist_success(
            command=command,
            idempotency_key=key,
            request_hash=request_hash,
            before=before,
            after=posting.wallet,
            entry=posting.entry,
            original=None,
            action=AuditAction.LEDGER_DEBIT,
        )


class RefundTransaction(_PostingUseCaseBase):
    async def execute(self, command: PostTransactionCommand) -> TransactionResult:
        if command.related_transaction_id is None:
            msg = "related_transaction_id is required for refunds"
            raise ValidationError(msg)
        key, request_hash, replay = await self._begin(command, operation="refund")
        if replay is not None:
            return replay
        before = await self._load_wallet(command.wallet_id)
        original = await self._ledger.get_by_id(command.related_transaction_id)
        if original is None:
            msg = f"transaction {command.related_transaction_id} not found"
            raise NotFoundError(msg)
        already_refunded = await self._ledger.sum_refunds_for(original.id)
        posting = self._poster.refund(
            before,
            original=original,
            amount_minor=command.amount_minor,
            already_refunded_minor=already_refunded,
            actor_id=command.actor_id,
            correlation_id=command.correlation_id,
            description=command.description,
        )
        return await self._persist_success(
            command=command,
            idempotency_key=key,
            request_hash=request_hash,
            before=before,
            after=posting.wallet,
            entry=posting.entry,
            original=None,
            action=AuditAction.LEDGER_REFUND,
        )


class ReverseTransaction(_PostingUseCaseBase):
    async def execute(self, command: PostTransactionCommand) -> TransactionResult:
        if command.related_transaction_id is None:
            msg = "related_transaction_id is required for reversals"
            raise ValidationError(msg)
        # Reversals always use the original amount; amount_minor in command must match.
        key, request_hash, replay = await self._begin(command, operation="reversal")
        if replay is not None:
            return replay
        before = await self._load_wallet(command.wallet_id)
        original = await self._ledger.get_by_id(command.related_transaction_id)
        if original is None:
            msg = f"transaction {command.related_transaction_id} not found"
            raise NotFoundError(msg)
        if command.amount_minor != original.amount_minor:
            msg = "reversal amount_minor must equal the original transaction amount"
            raise ValidationError(msg)
        already_refunded = await self._ledger.sum_refunds_for(original.id)
        has_reversal = await self._ledger.has_reversal_for(original.id)
        posting = self._poster.reverse(
            before,
            original=original,
            already_refunded_minor=already_refunded,
            has_existing_reversal=has_reversal,
            actor_id=command.actor_id,
            correlation_id=command.correlation_id,
            description=command.description,
        )
        return await self._persist_success(
            command=command,
            idempotency_key=key,
            request_hash=request_hash,
            before=before,
            after=posting.wallet,
            entry=posting.entry,
            original=posting.original_entry,
            action=AuditAction.LEDGER_REVERSAL,
        )


class GetTransaction:
    def __init__(self, ledger: LedgerRepository) -> None:
        self._ledger = ledger

    async def execute(self, transaction_id: UUID) -> TransactionResult:
        entry = await self._ledger.get_by_id(transaction_id)
        if entry is None:
            msg = f"transaction {transaction_id} not found"
            raise NotFoundError(msg)
        return TransactionResult.from_entry(entry)


class ListWalletTransactions:
    def __init__(self, ledger: LedgerRepository) -> None:
        self._ledger = ledger

    async def execute(self, wallet_id: UUID, *, limit: int = 100) -> list[TransactionResult]:
        entries = await self._ledger.list_by_wallet(wallet_id, limit=limit)
        return [TransactionResult.from_entry(entry) for entry in entries]
