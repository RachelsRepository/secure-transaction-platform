"""Build balanced journals for wallet money movements."""

from __future__ import annotations

from uuid import UUID

from stip.domain.accounting.journal import (
    AccountType,
    JournalEntry,
    JournalPosting,
    SystemAccountCode,
)
from stip.domain.ledger.entry import EntryType, LedgerEntry
from stip.domain.wallets.wallet import Wallet
from stip.infrastructure.persistence.journal_repository import SqlAlchemyJournalRepository


class JournalBuilder:
    def __init__(self, journals: SqlAlchemyJournalRepository) -> None:
        self._journals = journals

    async def record_for_entry(
        self,
        *,
        wallet: Wallet,
        entry: LedgerEntry,
        original: LedgerEntry | None = None,
        counterparty_wallet: Wallet | None = None,
    ) -> JournalEntry:
        available, held = await self._journals.ensure_wallet_accounts(
            wallet_id=wallet.id,
            currency=wallet.currency,
        )
        funding = await self._journals.ensure_system_account(
            code=SystemAccountCode.FUNDING_CLEARING,
            name="Funding clearing",
            account_type=AccountType.ASSET,
            currency=wallet.currency,
        )
        settlement = await self._journals.ensure_system_account(
            code=SystemAccountCode.PROVIDER_SETTLEMENT,
            name="Provider settlement",
            account_type=AccountType.ASSET,
            currency=wallet.currency,
        )

        amount = entry.amount_minor
        if counterparty_wallet is not None:
            other_available, _ = await self._journals.ensure_wallet_accounts(
                wallet_id=counterparty_wallet.id,
                currency=counterparty_wallet.currency,
            )
            postings = [
                JournalPosting.debit(account=available, amount_minor=amount),
                JournalPosting.credit(account=other_available, amount_minor=amount),
            ]
            reference = "wallet.transfer"
        elif entry.entry_type == EntryType.CREDIT:
            postings = [
                JournalPosting.debit(account=funding, amount_minor=amount),
                JournalPosting.credit(account=available, amount_minor=amount),
            ]
            reference = "wallet.credit"
        elif entry.entry_type == EntryType.DEBIT:
            postings = [
                JournalPosting.debit(account=available, amount_minor=amount),
                JournalPosting.credit(account=settlement, amount_minor=amount),
            ]
            reference = "wallet.debit"
        elif entry.entry_type == EntryType.REFUND:
            postings = [
                JournalPosting.debit(account=settlement, amount_minor=amount),
                JournalPosting.credit(account=available, amount_minor=amount),
            ]
            reference = "wallet.refund"
        elif entry.entry_type == EntryType.REVERSAL:
            if original is None:
                msg = "reversal journal requires original entry"
                raise ValueError(msg)
            if original.entry_type == EntryType.CREDIT:
                # Reverse funding into wallet: remove liability, return to clearing.
                postings = [
                    JournalPosting.debit(account=available, amount_minor=amount),
                    JournalPosting.credit(account=funding, amount_minor=amount),
                ]
            else:
                # Reverse a debit: restore liability from settlement.
                postings = [
                    JournalPosting.debit(account=settlement, amount_minor=amount),
                    JournalPosting.credit(account=available, amount_minor=amount),
                ]
            reference = "wallet.reversal"
        else:
            msg = f"unsupported entry type for journal: {entry.entry_type}"
            raise ValueError(msg)

        _ = held
        journal = JournalEntry.create(
            transaction_id=entry.id,
            reference=reference,
            currency=wallet.currency,
            postings=postings,
            description=entry.description,
        )
        return await self._journals.add_journal(journal)

    async def record_hold(
        self,
        *,
        wallet: Wallet,
        transaction_id: UUID,
        amount_minor: int,
        description: str | None = None,
    ) -> JournalEntry:
        available, held = await self._journals.ensure_wallet_accounts(
            wallet_id=wallet.id,
            currency=wallet.currency,
        )
        journal = JournalEntry.create(
            transaction_id=transaction_id,
            reference="wallet.hold",
            currency=wallet.currency,
            postings=[
                JournalPosting.debit(account=available, amount_minor=amount_minor),
                JournalPosting.credit(account=held, amount_minor=amount_minor),
            ],
            description=description,
        )
        return await self._journals.add_journal(journal)

    async def record_hold_release(
        self,
        *,
        wallet: Wallet,
        transaction_id: UUID,
        amount_minor: int,
        description: str | None = None,
    ) -> JournalEntry:
        available, held = await self._journals.ensure_wallet_accounts(
            wallet_id=wallet.id,
            currency=wallet.currency,
        )
        journal = JournalEntry.create(
            transaction_id=transaction_id,
            reference="wallet.hold_release",
            currency=wallet.currency,
            postings=[
                JournalPosting.debit(account=held, amount_minor=amount_minor),
                JournalPosting.credit(account=available, amount_minor=amount_minor),
            ],
            description=description,
        )
        return await self._journals.add_journal(journal)

    async def record_hold_capture(
        self,
        *,
        wallet: Wallet,
        transaction_id: UUID,
        amount_minor: int,
        description: str | None = None,
    ) -> JournalEntry:
        _, held = await self._journals.ensure_wallet_accounts(
            wallet_id=wallet.id,
            currency=wallet.currency,
        )
        settlement = await self._journals.ensure_system_account(
            code=SystemAccountCode.PROVIDER_SETTLEMENT,
            name="Provider settlement",
            account_type=AccountType.ASSET,
            currency=wallet.currency,
        )
        journal = JournalEntry.create(
            transaction_id=transaction_id,
            reference="wallet.hold_capture",
            currency=wallet.currency,
            postings=[
                JournalPosting.debit(account=held, amount_minor=amount_minor),
                JournalPosting.credit(account=settlement, amount_minor=amount_minor),
            ],
            description=description,
        )
        return await self._journals.add_journal(journal)
