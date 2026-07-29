"""Unit tests for wallet use cases with an in-memory repository."""

from uuid import uuid4

import pytest

from stip.application.wallets.dto import CreateWalletCommand, UpdateWalletCommand
from stip.application.wallets.use_cases import (
    CreateWallet,
    DeleteWallet,
    GetWallet,
    ListWallets,
    UpdateWallet,
)
from stip.domain.exceptions import ConflictError, NotFoundError
from stip.domain.wallets.value_objects import WalletStatus
from tests.fakes import InMemoryWalletRepository


@pytest.fixture
def repository() -> InMemoryWalletRepository:
    return InMemoryWalletRepository()


@pytest.mark.asyncio
async def test_create_and_get_wallet(repository: InMemoryWalletRepository) -> None:
    owner_id = uuid4()
    created = await CreateWallet(repository).execute(
        CreateWalletCommand(owner_id=owner_id, currency="USD"),
    )
    fetched = await GetWallet(repository).execute(created.id)
    assert fetched.id == created.id
    assert fetched.owner_id == owner_id
    assert fetched.currency == "USD"
    assert fetched.available_balance_minor == 0
    assert fetched.pending_balance_minor == 0
    assert fetched.status == WalletStatus.ACTIVE


@pytest.mark.asyncio
async def test_list_wallets_filters_by_owner(repository: InMemoryWalletRepository) -> None:
    owner_a = uuid4()
    owner_b = uuid4()
    await CreateWallet(repository).execute(CreateWalletCommand(owner_id=owner_a, currency="USD"))
    await CreateWallet(repository).execute(CreateWalletCommand(owner_id=owner_a, currency="EUR"))
    await CreateWallet(repository).execute(CreateWalletCommand(owner_id=owner_b, currency="USD"))

    wallets = await ListWallets(repository).execute(owner_a)
    assert len(wallets) == 2
    assert {wallet.currency for wallet in wallets} == {"USD", "EUR"}


@pytest.mark.asyncio
async def test_update_wallet_status(repository: InMemoryWalletRepository) -> None:
    created = await CreateWallet(repository).execute(
        CreateWalletCommand(owner_id=uuid4(), currency="USD"),
    )
    updated = await UpdateWallet(repository).execute(
        UpdateWalletCommand(wallet_id=created.id, status=WalletStatus.FROZEN),
    )
    assert updated.status == WalletStatus.FROZEN


@pytest.mark.asyncio
async def test_get_missing_wallet_raises(repository: InMemoryWalletRepository) -> None:
    with pytest.raises(NotFoundError):
        await GetWallet(repository).execute(uuid4())


@pytest.mark.asyncio
async def test_update_missing_wallet_raises(repository: InMemoryWalletRepository) -> None:
    with pytest.raises(NotFoundError):
        await UpdateWallet(repository).execute(
            UpdateWalletCommand(wallet_id=uuid4(), status=WalletStatus.FROZEN),
        )


@pytest.mark.asyncio
async def test_delete_missing_wallet_raises(repository: InMemoryWalletRepository) -> None:
    with pytest.raises(NotFoundError):
        await DeleteWallet(repository).execute(uuid4())

    created = await CreateWallet(repository).execute(
        CreateWalletCommand(owner_id=uuid4(), currency="USD"),
    )
    with pytest.raises(ConflictError):
        await DeleteWallet(repository).execute(created.id)

    await UpdateWallet(repository).execute(
        UpdateWalletCommand(wallet_id=created.id, status=WalletStatus.CLOSED),
    )
    await DeleteWallet(repository).execute(created.id)
    with pytest.raises(NotFoundError):
        await GetWallet(repository).execute(created.id)
