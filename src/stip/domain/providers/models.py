"""Provider names, payment/callback models, and provider-specific errors."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from stip.domain.exceptions import DomainError, TemporaryError, ValidationError
from stip.domain.wallets.value_objects import ensure_non_negative_balance, normalize_currency


class ProviderName(StrEnum):
    NEXUSPAY = "nexuspay"
    ORBITCLEAR = "orbitclear"
    LEDGERLINK = "ledgerlink"


class ProviderPaymentStatus(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DECLINED = "declined"


class ProviderEventType(StrEnum):
    PAYMENT_SUCCEEDED = "payment.succeeded"
    PAYMENT_FAILED = "payment.failed"
    PAYMENT_DECLINED = "payment.declined"
    REFUND_SUCCEEDED = "refund.succeeded"


class TemporaryProviderError(TemporaryError):
    """Retryable provider failure (timeouts, 429, 5xx, connectivity)."""


class PermanentProviderError(DomainError):
    """Non-retryable provider failure (4xx business / auth / not found)."""


@dataclass(frozen=True, slots=True)
class ProviderPaymentRequest:
    """Canonical outbound payment request (provider-agnostic)."""

    amount_minor: int
    currency: str
    reference: str
    idempotency_key: str
    metadata: dict[str, str]

    def __post_init__(self) -> None:
        if self.amount_minor <= 0:
            msg = "amount_minor must be greater than 0"
            raise ValidationError(msg)
        object.__setattr__(self, "currency", normalize_currency(self.currency))
        if not self.reference.strip():
            msg = "reference must not be empty"
            raise ValidationError(msg)
        if not self.idempotency_key.strip():
            msg = "idempotency_key must not be empty"
            raise ValidationError(msg)


@dataclass(frozen=True, slots=True)
class ProviderPaymentResult:
    """Canonical outbound payment response."""

    provider: ProviderName
    external_id: str
    status: ProviderPaymentStatus
    amount_minor: int
    currency: str
    reference: str
    raw: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ProviderCallbackEvent:
    """Canonical inbound provider callback/webhook event."""

    provider: ProviderName
    event_id: str
    event_type: ProviderEventType
    external_payment_id: str
    status: ProviderPaymentStatus
    amount_minor: int
    currency: str
    occurred_at: datetime
    raw: dict[str, Any]

    def __post_init__(self) -> None:
        if not self.event_id.strip():
            msg = "event_id must not be empty"
            raise ValidationError(msg)
        if not self.external_payment_id.strip():
            msg = "external_payment_id must not be empty"
            raise ValidationError(msg)
        object.__setattr__(self, "currency", normalize_currency(self.currency))
        ensure_non_negative_balance(self.amount_minor, field_name="amount_minor")


@dataclass(frozen=True, slots=True)
class ProcessedCallback:
    """Result of processing an inbound provider callback."""

    id: UUID
    provider: ProviderName
    event_id: str
    duplicate: bool
    event_type: ProviderEventType
    external_payment_id: str
    status: ProviderPaymentStatus
    processed_at: datetime

    @classmethod
    def create(
        cls,
        *,
        provider: ProviderName,
        event: ProviderCallbackEvent,
        duplicate: bool,
        processed_id: UUID | None = None,
        now: datetime | None = None,
    ) -> ProcessedCallback:
        return cls(
            id=processed_id or uuid4(),
            provider=provider,
            event_id=event.event_id,
            duplicate=duplicate,
            event_type=event.event_type,
            external_payment_id=event.external_payment_id,
            status=event.status,
            processed_at=now or datetime.now(UTC),
        )
