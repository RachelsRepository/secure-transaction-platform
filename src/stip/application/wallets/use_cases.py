"""Wallet CRUD use cases."""

from __future__ import annotations

from uuid import UUID

from stip.application.wallets.dto import (
    CreateWalletCommand,
    UpdateWalletCommand,
    WalletResult,
)
from stip.application.wallets.ports import WalletRepository
from stip.domain.exceptions import NotFoundError
from stip.domain.wallets.wallet import Wallet


class CreateWallet:
    def __init__(self, repository: WalletRepository) -> None:
        self._repository = repository

    async def execute(self, command: CreateWalletCommand) -> WalletResult:
        wallet = Wallet.create(owner_id=command.owner_id, currency=command.currency)
        stored = await self._repository.add(wallet)
        return WalletResult.from_domain(stored)


class GetWallet:
    def __init__(self, repository: WalletRepository) -> None:
        self._repository = repository

    async def execute(self, wallet_id: UUID) -> WalletResult:
        wallet = await self._repository.get_by_id(wallet_id)
        if wallet is None:
            msg = f"wallet {wallet_id} not found"
            raise NotFoundError(msg)
        return WalletResult.from_domain(wallet)


class ListWallets:
    def __init__(self, repository: WalletRepository) -> None:
        self._repository = repository

    async def execute(self, owner_id: UUID) -> list[WalletResult]:
        wallets = await self._repository.list_by_owner(owner_id)
        return [WalletResult.from_domain(wallet) for wallet in wallets]


class UpdateWallet:
    def __init__(self, repository: WalletRepository) -> None:
        self._repository = repository

    async def execute(self, command: UpdateWalletCommand) -> WalletResult:
        wallet = await self._repository.get_by_id(command.wallet_id)
        if wallet is None:
            msg = f"wallet {command.wallet_id} not found"
            raise NotFoundError(msg)
        updated = wallet.transition_status(command.status)
        stored = await self._repository.save(updated)
        return WalletResult.from_domain(stored)


class DeleteWallet:
    def __init__(self, repository: WalletRepository) -> None:
        self._repository = repository

    async def execute(self, wallet_id: UUID) -> None:
        wallet = await self._repository.get_by_id(wallet_id)
        if wallet is None:
            msg = f"wallet {wallet_id} not found"
            raise NotFoundError(msg)
        wallet.assert_deletable()
        await self._repository.delete(wallet_id)
