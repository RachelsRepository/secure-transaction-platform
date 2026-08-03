"""Audit log domain model."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4


class AuditAction(StrEnum):
    """Canonical audit action names for ledger mutations."""

    LEDGER_CREDIT = "ledger.credit"
    LEDGER_DEBIT = "ledger.debit"
    LEDGER_REFUND = "ledger.refund"
    LEDGER_REVERSAL = "ledger.reversal"
    LEDGER_TRANSFER = "ledger.transfer"
    LEDGER_HOLD = "ledger.hold"
    LEDGER_CAPTURE = "ledger.capture"
    LEDGER_RELEASE = "ledger.release"


class AuditResourceType(StrEnum):
    LEDGER_ENTRY = "ledger_entry"


@dataclass(frozen=True, slots=True)
class AuditLog:
    """Immutable audit record for a sensitive mutation."""

    id: UUID
    actor_id: UUID
    action: str
    resource_type: str
    resource_id: UUID
    wallet_id: UUID | None
    correlation_id: UUID
    before_state: dict[str, Any] | None
    after_state: dict[str, Any] | None
    created_at: datetime

    @classmethod
    def create(
        cls,
        *,
        actor_id: UUID,
        action: str | AuditAction,
        resource_type: str | AuditResourceType,
        resource_id: UUID,
        correlation_id: UUID,
        wallet_id: UUID | None = None,
        before_state: dict[str, Any] | None = None,
        after_state: dict[str, Any] | None = None,
        audit_id: UUID | None = None,
        now: datetime | None = None,
    ) -> AuditLog:
        return cls(
            id=audit_id or uuid4(),
            actor_id=actor_id,
            action=str(action),
            resource_type=str(resource_type),
            resource_id=resource_id,
            wallet_id=wallet_id,
            correlation_id=correlation_id,
            before_state=before_state,
            after_state=after_state,
            created_at=now or datetime.now(UTC),
        )
