"""Application DTOs for wallet use cases."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from stip.domain.wallets.value_objects import WalletStatus
from stip.domain.wallets.wallet import Wallet


@dataclass(frozen=True, slots=True)
class CreateWalletCommand:
    owner_id: UUID
    currency: str


@dataclass(frozen=True, slots=True)
class UpdateWalletCommand:
    wallet_id: UUID
    status: WalletStatus


@dataclass(frozen=True, slots=True)
class WalletResult:
    id: UUID
    owner_id: UUID
    currency: str
    available_balance_minor: int
    pending_balance_minor: int
    status: WalletStatus
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_domain(cls, wallet: Wallet) -> WalletResult:
        return cls(
            id=wallet.id,
            owner_id=wallet.owner_id,
            currency=wallet.currency,
            available_balance_minor=wallet.available_balance_minor,
            pending_balance_minor=wallet.pending_balance_minor,
            status=wallet.status,
            created_at=wallet.created_at,
            updated_at=wallet.updated_at,
        )
