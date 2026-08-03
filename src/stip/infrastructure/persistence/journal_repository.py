"""Journal / account repository for double-entry persistence."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stip.domain.accounting.journal import (
    AccountType,
    JournalEntry,
    LedgerAccount,
    SystemAccountCode,
    wallet_available_code,
    wallet_held_code,
)
from stip.infrastructure.persistence.accounting_models import (
    JournalModel,
    JournalPostingModel,
    LedgerAccountModel,
)


class SqlAlchemyJournalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_account_by_code(self, code: str) -> LedgerAccount | None:
        model = await self._session.scalar(
            select(LedgerAccountModel).where(LedgerAccountModel.code == code)
        )
        return None if model is None else self._to_account(model)

    async def ensure_system_account(
        self,
        *,
        code: SystemAccountCode,
        name: str,
        account_type: AccountType,
        currency: str,
    ) -> LedgerAccount:
        existing = await self.get_account_by_code(code.value)
        if existing is not None:
            if existing.currency != currency:
                # Create currency-specific system account variant.
                variant = f"{code.value}:{currency.lower()}"
                existing_variant = await self.get_account_by_code(variant)
                if existing_variant is not None:
                    return existing_variant
                account = LedgerAccount.create(
                    code=variant,
                    name=f"{name} ({currency})",
                    account_type=account_type,
                    currency=currency,
                )
                return await self._add_account(account)
            return existing
        account = LedgerAccount.create(
            code=code.value,
            name=name,
            account_type=account_type,
            currency=currency,
        )
        return await self._add_account(account)

    async def ensure_wallet_accounts(
        self,
        *,
        wallet_id: UUID,
        currency: str,
    ) -> tuple[LedgerAccount, LedgerAccount]:
        available = await self.get_account_by_code(wallet_available_code(wallet_id))
        if available is None:
            available = await self._add_account(
                LedgerAccount.create(
                    code=wallet_available_code(wallet_id),
                    name=f"Wallet {wallet_id} available",
                    account_type=AccountType.LIABILITY,
                    currency=currency,
                    wallet_id=wallet_id,
                )
            )
        held = await self.get_account_by_code(wallet_held_code(wallet_id))
        if held is None:
            held = await self._add_account(
                LedgerAccount.create(
                    code=wallet_held_code(wallet_id),
                    name=f"Wallet {wallet_id} held",
                    account_type=AccountType.LIABILITY,
                    currency=currency,
                    wallet_id=wallet_id,
                )
            )
        return available, held

    async def add_journal(self, journal: JournalEntry) -> JournalEntry:
        self._session.add(
            JournalModel(
                id=journal.id,
                transaction_id=journal.transaction_id,
                reference=journal.reference,
                currency=journal.currency,
                description=journal.description,
                total_debit_minor=journal.total_minor,
                total_credit_minor=journal.total_minor,
                effective_at=journal.effective_at,
                created_at=journal.created_at,
            )
        )
        for posting in journal.postings:
            self._session.add(
                JournalPostingModel(
                    id=posting.id,
                    journal_id=journal.id,
                    account_id=posting.account_id,
                    direction=posting.direction,
                    amount_minor=posting.amount_minor,
                    currency=posting.currency,
                )
            )
        await self._session.flush()
        return journal

    async def get_by_transaction_id(self, transaction_id: UUID) -> JournalEntry | None:
        model = await self._session.scalar(
            select(JournalModel).where(JournalModel.transaction_id == transaction_id)
        )
        if model is None:
            return None
        postings = (
            await self._session.scalars(
                select(JournalPostingModel).where(JournalPostingModel.journal_id == model.id)
            )
        ).all()
        accounts = {
            account.id: account
            for account in (
                await self._session.scalars(
                    select(LedgerAccountModel).where(
                        LedgerAccountModel.id.in_([p.account_id for p in postings])
                    )
                )
            ).all()
        }
        from stip.domain.accounting.journal import JournalPosting

        domain_postings = [
            JournalPosting(
                id=p.id,
                account_id=p.account_id,
                account_code=accounts[p.account_id].code,
                direction=p.direction,
                amount_minor=p.amount_minor,
                currency=p.currency,
            )
            for p in postings
        ]
        return JournalEntry(
            id=model.id,
            transaction_id=model.transaction_id,
            reference=model.reference,
            currency=model.currency,
            description=model.description,
            postings=tuple(domain_postings),
            effective_at=model.effective_at,
            created_at=model.created_at,
        )

    async def _add_account(self, account: LedgerAccount) -> LedgerAccount:
        model = LedgerAccountModel(
            id=account.id or uuid4(),
            code=account.code,
            name=account.name,
            account_type=account.account_type.value,
            currency=account.currency,
            wallet_id=account.wallet_id,
            created_at=account.created_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return self._to_account(model)

    @staticmethod
    def _to_account(model: LedgerAccountModel) -> LedgerAccount:
        return LedgerAccount(
            id=model.id,
            code=model.code,
            name=model.name,
            account_type=AccountType(model.account_type),
            currency=model.currency,
            wallet_id=model.wallet_id,
            created_at=model.created_at,
        )
