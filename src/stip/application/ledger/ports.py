"""Outbound ports for ledger posting."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from stip.domain.audit.audit_log import AuditLog
from stip.domain.ledger.entry import LedgerEntry


class LedgerRepository(Protocol):
    async def add(self, entry: LedgerEntry) -> LedgerEntry: ...

    async def get_by_id(self, entry_id: UUID) -> LedgerEntry | None: ...

    async def save(self, entry: LedgerEntry) -> LedgerEntry: ...

    async def sum_refunds_for(self, entry_id: UUID) -> int: ...

    async def has_reversal_for(self, entry_id: UUID) -> bool: ...

    async def list_by_wallet(self, wallet_id: UUID, *, limit: int = 100) -> list[LedgerEntry]: ...


class IdempotencyRepository(Protocol):
    async def get(self, *, actor_id: UUID, idempotency_key: str) -> IdempotencyRecord | None: ...

    async def create(self, record: IdempotencyRecord) -> IdempotencyRecord: ...


class AuditRepository(Protocol):
    async def add(self, audit: AuditLog) -> AuditLog: ...


@dataclass(frozen=True, slots=True)
class IdempotencyRecord:
    """Stored idempotent request outcome."""

    actor_id: UUID
    idempotency_key: str
    request_hash: str
    transaction_id: UUID
    response_payload: dict[str, Any]
