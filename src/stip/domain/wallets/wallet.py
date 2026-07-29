"""Wallet aggregate root."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

from stip.domain.exceptions import ConflictError, ValidationError
from stip.domain.wallets.value_objects import (
    WalletStatus,
    ensure_non_negative_balance,
    normalize_currency,
)

_ALLOWED_STATUS_TRANSITIONS: dict[WalletStatus, frozenset[WalletStatus]] = {
    WalletStatus.ACTIVE: frozenset({WalletStatus.FROZEN, WalletStatus.CLOSED}),
    WalletStatus.FROZEN: frozenset({WalletStatus.ACTIVE, WalletStatus.CLOSED}),
    WalletStatus.CLOSED: frozenset(),
}


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class Wallet:
    """Wallet aggregate owned by a single user (owner_id).

    Balances are stored in integer minor units for the wallet currency.
    ``available_balance_minor`` is spendable; ``pending_balance_minor`` is
    reserved/in-flight and not yet settled.
    """

    id: UUID
    owner_id: UUID
    currency: str
    available_balance_minor: int
    pending_balance_minor: int
    status: WalletStatus
    created_at: datetime
    updated_at: datetime

    @classmethod
    def create(
        cls,
        *,
        owner_id: UUID,
        currency: str,
        wallet_id: UUID | None = None,
        now: datetime | None = None,
    ) -> Wallet:
        """Create a new active wallet with zero balances."""
        timestamp = now or _utc_now()
        return cls(
            id=wallet_id or uuid4(),
            owner_id=owner_id,
            currency=normalize_currency(currency),
            available_balance_minor=0,
            pending_balance_minor=0,
            status=WalletStatus.ACTIVE,
            created_at=timestamp,
            updated_at=timestamp,
        )

    def transition_status(
        self,
        new_status: WalletStatus,
        *,
        now: datetime | None = None,
    ) -> Wallet:
        """Return a copy with an updated status if the transition is allowed."""
        if new_status == self.status:
            return self

        allowed = _ALLOWED_STATUS_TRANSITIONS[self.status]
        if new_status not in allowed:
            msg = f"cannot transition wallet status from {self.status} to {new_status}"
            raise ConflictError(msg)

        if new_status == WalletStatus.CLOSED and not self.has_zero_balances():
            msg = "cannot close a wallet with non-zero available or pending balance"
            raise ConflictError(msg)

        return replace(self, status=new_status, updated_at=now or _utc_now())

    def has_zero_balances(self) -> bool:
        return self.available_balance_minor == 0 and self.pending_balance_minor == 0

    def assert_deletable(self) -> None:
        """Raise if the wallet cannot be permanently removed."""
        if not self.has_zero_balances():
            msg = "cannot delete a wallet with non-zero available or pending balance"
            raise ConflictError(msg)
        if self.status != WalletStatus.CLOSED:
            msg = "wallet must be closed before deletion"
            raise ConflictError(msg)

    def with_balances(
        self,
        *,
        available_balance_minor: int,
        pending_balance_minor: int,
        now: datetime | None = None,
    ) -> Wallet:
        """Return a copy with replaced balances (used by ledger posting later)."""
        if self.status == WalletStatus.CLOSED:
            msg = "cannot change balances on a closed wallet"
            raise ConflictError(msg)
        return replace(
            self,
            available_balance_minor=ensure_non_negative_balance(
                available_balance_minor,
                field_name="available_balance_minor",
            ),
            pending_balance_minor=ensure_non_negative_balance(
                pending_balance_minor,
                field_name="pending_balance_minor",
            ),
            updated_at=now or _utc_now(),
        )

    def __post_init__(self) -> None:
        object.__setattr__(self, "currency", normalize_currency(self.currency))
        object.__setattr__(
            self,
            "available_balance_minor",
            ensure_non_negative_balance(
                self.available_balance_minor,
                field_name="available_balance_minor",
            ),
        )
        object.__setattr__(
            self,
            "pending_balance_minor",
            ensure_non_negative_balance(
                self.pending_balance_minor,
                field_name="pending_balance_minor",
            ),
        )
        if not isinstance(self.status, WalletStatus):
            msg = "status must be a WalletStatus"
            raise ValidationError(msg)
