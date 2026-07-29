"""Outbound ports for wallet persistence."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from stip.domain.wallets.wallet import Wallet


class WalletRepository(Protocol):
    """Persistence port for the Wallet aggregate."""

    async def add(self, wallet: Wallet) -> Wallet:
        """Persist a new wallet and return the stored aggregate."""

    async def get_by_id(self, wallet_id: UUID) -> Wallet | None:
        """Load a wallet by id, or None if missing."""

    async def get_by_id_for_update(self, wallet_id: UUID) -> Wallet | None:
        """Load a wallet with a row-level lock for safe balance mutations."""

    async def list_by_owner(self, owner_id: UUID) -> list[Wallet]:
        """List all wallets owned by ``owner_id``, newest first."""

    async def save(self, wallet: Wallet) -> Wallet:
        """Update an existing wallet and return the stored aggregate."""

    async def delete(self, wallet_id: UUID) -> None:
        """Permanently remove a wallet row."""
