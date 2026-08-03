"""Wallet hold aggregate for authorization / capture / release."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from stip.domain.exceptions import ConflictError, ValidationError
from stip.domain.money import ensure_bounded_positive_amount
from stip.domain.wallets.value_objects import normalize_currency


class HoldStatus(StrEnum):
    ACTIVE = "active"
    CAPTURED = "captured"
    RELEASED = "released"
    EXPIRED = "expired"


_TERMINAL = frozenset({HoldStatus.CAPTURED, HoldStatus.RELEASED, HoldStatus.EXPIRED})


@dataclass(frozen=True, slots=True)
class WalletHold:
    id: UUID
    wallet_id: UUID
    amount_minor: int
    captured_minor: int
    released_minor: int
    currency: str
    status: HoldStatus
    actor_id: UUID
    correlation_id: UUID
    expires_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def create(
        cls,
        *,
        wallet_id: UUID,
        amount_minor: int,
        currency: str,
        actor_id: UUID,
        correlation_id: UUID | None = None,
        expires_at: datetime | None = None,
        hold_id: UUID | None = None,
        now: datetime | None = None,
    ) -> WalletHold:
        ensure_bounded_positive_amount(amount_minor)
        timestamp = now or datetime.now(UTC)
        return cls(
            id=hold_id or uuid4(),
            wallet_id=wallet_id,
            amount_minor=amount_minor,
            captured_minor=0,
            released_minor=0,
            currency=normalize_currency(currency),
            status=HoldStatus.ACTIVE,
            actor_id=actor_id,
            correlation_id=correlation_id or uuid4(),
            expires_at=expires_at,
            created_at=timestamp,
            updated_at=timestamp,
        )

    @property
    def remaining_minor(self) -> int:
        return self.amount_minor - self.captured_minor - self.released_minor

    def is_expired(self, *, now: datetime | None = None) -> bool:
        if self.expires_at is None:
            return False
        return (now or datetime.now(UTC)) >= self.expires_at

    def capture(self, amount_minor: int, *, now: datetime | None = None) -> WalletHold:
        self._assert_active(now=now)
        ensure_bounded_positive_amount(amount_minor)
        if amount_minor > self.remaining_minor:
            msg = (
                f"capture exceeds remaining hold: remaining={self.remaining_minor} "
                f"requested={amount_minor}"
            )
            raise ConflictError(msg)
        captured = self.captured_minor + amount_minor
        remaining = self.amount_minor - captured - self.released_minor
        status = HoldStatus.CAPTURED if remaining == 0 else HoldStatus.ACTIVE
        return replace(
            self,
            captured_minor=captured,
            status=status,
            updated_at=now or datetime.now(UTC),
        )

    def release(
        self,
        amount_minor: int | None = None,
        *,
        now: datetime | None = None,
    ) -> WalletHold:
        self._assert_active(now=now)
        release_amount = self.remaining_minor if amount_minor is None else amount_minor
        ensure_bounded_positive_amount(release_amount)
        if release_amount > self.remaining_minor:
            msg = (
                f"release exceeds remaining hold: remaining={self.remaining_minor} "
                f"requested={release_amount}"
            )
            raise ConflictError(msg)
        released = self.released_minor + release_amount
        remaining = self.amount_minor - self.captured_minor - released
        status = HoldStatus.RELEASED if remaining == 0 else HoldStatus.ACTIVE
        return replace(
            self,
            released_minor=released,
            status=status,
            updated_at=now or datetime.now(UTC),
        )

    def mark_expired(self, *, now: datetime | None = None) -> WalletHold:
        if self.status in _TERMINAL:
            msg = f"cannot expire hold in status {self.status}"
            raise ConflictError(msg)
        if self.remaining_minor <= 0:
            msg = "hold has no remaining amount to expire"
            raise ConflictError(msg)
        return replace(
            self,
            released_minor=self.released_minor + self.remaining_minor,
            status=HoldStatus.EXPIRED,
            updated_at=now or datetime.now(UTC),
        )

    def _assert_active(self, *, now: datetime | None = None) -> None:
        if self.status != HoldStatus.ACTIVE:
            msg = f"hold is not active (status={self.status})"
            raise ConflictError(msg)
        if self.is_expired(now=now):
            msg = "hold has expired"
            raise ConflictError(msg)
        if self.remaining_minor <= 0:
            msg = "hold has no remaining amount"
            raise ConflictError(msg)

    def __post_init__(self) -> None:
        object.__setattr__(self, "currency", normalize_currency(self.currency))
        if self.amount_minor <= 0:
            msg = "amount_minor must be greater than 0"
            raise ValidationError(msg)
        if self.captured_minor < 0 or self.released_minor < 0:
            msg = "captured_minor and released_minor must be >= 0"
            raise ValidationError(msg)
        if self.captured_minor + self.released_minor > self.amount_minor:
            msg = "captured + released cannot exceed amount"
            raise ValidationError(msg)
