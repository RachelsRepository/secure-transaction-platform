"""Hold use-case tests with in-memory repositories."""

from uuid import UUID, uuid4

import pytest

from stip.application.ledger.holds import (
    CaptureHold,
    HoldCommand,
    HoldMutationCommand,
    PlaceHold,
    ReleaseHold,
)
from stip.domain.accounting.journal import AccountType, JournalEntry, JournalPosting, LedgerAccount
from stip.domain.holds.hold import HoldStatus, WalletHold
from stip.domain.ledger.posting import LedgerPoster
from stip.domain.wallets.wallet import Wallet
from tests.fakes import ledger_stack


def _dummy_journal(transaction_id: UUID, currency: str) -> JournalEntry:
    left = LedgerAccount.create(
        code="a",
        name="a",
        account_type=AccountType.ASSET,
        currency=currency,
    )
    right = LedgerAccount.create(
        code="b",
        name="b",
        account_type=AccountType.LIABILITY,
        currency=currency,
    )
    return JournalEntry.create(
        transaction_id=transaction_id,
        reference="wallet.hold",
        currency=currency,
        postings=[
            JournalPosting.debit(account=left, amount_minor=1),
            JournalPosting.credit(account=right, amount_minor=1),
        ],
    )


class InMemoryHoldRepository:
    def __init__(self) -> None:
        self._items: dict[UUID, WalletHold] = {}

    async def add(self, hold: WalletHold) -> WalletHold:
        self._items[hold.id] = hold
        return hold

    async def get_by_id_for_update(self, hold_id: UUID) -> WalletHold | None:
        return self._items.get(hold_id)

    async def save(self, hold: WalletHold) -> WalletHold:
        self._items[hold.id] = hold
        return hold


class FakeJournals:
    async def record_hold(self, **kwargs: object) -> JournalEntry:
        wallet = kwargs["wallet"]
        assert isinstance(wallet, Wallet)
        transaction_id = kwargs["transaction_id"]
        assert isinstance(transaction_id, UUID)
        return _dummy_journal(transaction_id, wallet.currency)

    async def record_hold_capture(self, **kwargs: object) -> JournalEntry:
        return await self.record_hold(**kwargs)

    async def record_hold_release(self, **kwargs: object) -> JournalEntry:
        return await self.record_hold(**kwargs)


@pytest.mark.asyncio
async def test_place_capture_release_hold_flow() -> None:
    wallets, _ledger, idempotency, audits, outbox = ledger_stack()
    holds = InMemoryHoldRepository()
    journals = FakeJournals()
    actor = uuid4()
    base = Wallet.create(owner_id=uuid4(), currency="USD")
    credited = LedgerPoster().credit(base, amount_minor=5000, actor_id=actor).wallet
    wallet = await wallets.add(credited)

    place = PlaceHold(
        wallets=wallets,
        holds=holds,  # type: ignore[arg-type]
        idempotency=idempotency,
        audits=audits,
        outbox=outbox,
        journals=journals,  # type: ignore[arg-type]
    )
    placed = await place.execute(
        HoldCommand(
            wallet_id=wallet.id,
            actor_id=actor,
            amount_minor=1000,
            idempotency_key="hold-1",
        )
    )
    assert placed.status == HoldStatus.ACTIVE
    assert placed.wallet_pending_balance_minor == 1000

    capture = CaptureHold(
        wallets=wallets,
        holds=holds,  # type: ignore[arg-type]
        idempotency=idempotency,
        audits=audits,
        outbox=outbox,
        journals=journals,  # type: ignore[arg-type]
    )
    captured = await capture.execute(
        HoldMutationCommand(
            hold_id=placed.id,
            actor_id=actor,
            amount_minor=400,
            idempotency_key="cap-1",
        )
    )
    assert captured.captured_minor == 400
    assert captured.remaining_minor == 600

    release = ReleaseHold(
        wallets=wallets,
        holds=holds,  # type: ignore[arg-type]
        idempotency=idempotency,
        audits=audits,
        outbox=outbox,
        journals=journals,  # type: ignore[arg-type]
    )
    released = await release.execute(
        HoldMutationCommand(
            hold_id=placed.id,
            actor_id=actor,
            amount_minor=None,
            idempotency_key="rel-1",
        )
    )
    assert released.remaining_minor == 0
    assert released.status == HoldStatus.RELEASED
