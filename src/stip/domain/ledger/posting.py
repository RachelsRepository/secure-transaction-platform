"""Domain service for posting ledger entries against a wallet."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from stip.domain.exceptions import ConflictError, InsufficientFundsError, ValidationError
from stip.domain.ledger.entry import EntryStatus, EntryType, LedgerEntry
from stip.domain.wallets.value_objects import WalletStatus
from stip.domain.wallets.wallet import Wallet


@dataclass(frozen=True, slots=True)
class PostingResult:
    wallet: Wallet
    entry: LedgerEntry
    original_entry: LedgerEntry | None = None


class LedgerPoster:
    """Applies credit/debit/refund/reversal rules to a locked wallet aggregate."""

    def credit(
        self,
        wallet: Wallet,
        *,
        amount_minor: int,
        actor_id: UUID,
        correlation_id: UUID | None = None,
        description: str | None = None,
    ) -> PostingResult:
        self._assert_wallet_active(wallet)
        entry = LedgerEntry.create(
            wallet_id=wallet.id,
            entry_type=EntryType.CREDIT,
            amount_minor=amount_minor,
            currency=wallet.currency,
            actor_id=actor_id,
            correlation_id=correlation_id,
            description=description,
        )
        updated = wallet.with_balances(
            available_balance_minor=wallet.available_balance_minor + entry.amount_minor,
            pending_balance_minor=wallet.pending_balance_minor,
        )
        return PostingResult(wallet=updated, entry=entry)

    def debit(
        self,
        wallet: Wallet,
        *,
        amount_minor: int,
        actor_id: UUID,
        correlation_id: UUID | None = None,
        description: str | None = None,
    ) -> PostingResult:
        self._assert_wallet_active(wallet)
        entry = LedgerEntry.create(
            wallet_id=wallet.id,
            entry_type=EntryType.DEBIT,
            amount_minor=amount_minor,
            currency=wallet.currency,
            actor_id=actor_id,
            correlation_id=correlation_id,
            description=description,
        )
        if wallet.available_balance_minor < entry.amount_minor:
            msg = (
                f"insufficient funds: available={wallet.available_balance_minor} "
                f"requested={entry.amount_minor}"
            )
            raise InsufficientFundsError(msg)
        updated = wallet.with_balances(
            available_balance_minor=wallet.available_balance_minor - entry.amount_minor,
            pending_balance_minor=wallet.pending_balance_minor,
        )
        return PostingResult(wallet=updated, entry=entry)

    def refund(
        self,
        wallet: Wallet,
        *,
        original: LedgerEntry,
        amount_minor: int,
        already_refunded_minor: int,
        actor_id: UUID,
        correlation_id: UUID | None = None,
        description: str | None = None,
    ) -> PostingResult:
        self._assert_wallet_active(wallet)
        if original.wallet_id != wallet.id:
            msg = "refund original entry does not belong to wallet"
            raise ValidationError(msg)
        if original.entry_type != EntryType.DEBIT:
            msg = "refunds are only allowed against debit entries"
            raise ValidationError(msg)
        if original.status != EntryStatus.POSTED:
            msg = "cannot refund a reversed debit"
            raise ConflictError(msg)
        if already_refunded_minor < 0:
            msg = "already_refunded_minor must be >= 0"
            raise ValidationError(msg)

        remaining = original.amount_minor - already_refunded_minor
        if amount_minor > remaining:
            msg = (
                f"refund exceeds remaining refundable amount: "
                f"remaining={remaining} requested={amount_minor}"
            )
            raise ConflictError(msg)

        entry = LedgerEntry.create(
            wallet_id=wallet.id,
            entry_type=EntryType.REFUND,
            amount_minor=amount_minor,
            currency=wallet.currency,
            actor_id=actor_id,
            correlation_id=correlation_id,
            related_entry_id=original.id,
            description=description,
        )
        updated = wallet.with_balances(
            available_balance_minor=wallet.available_balance_minor + entry.amount_minor,
            pending_balance_minor=wallet.pending_balance_minor,
        )
        return PostingResult(wallet=updated, entry=entry, original_entry=original)

    def reverse(
        self,
        wallet: Wallet,
        *,
        original: LedgerEntry,
        already_refunded_minor: int,
        has_existing_reversal: bool,
        actor_id: UUID,
        correlation_id: UUID | None = None,
        description: str | None = None,
    ) -> PostingResult:
        self._assert_wallet_active(wallet)
        if original.wallet_id != wallet.id:
            msg = "reversal original entry does not belong to wallet"
            raise ValidationError(msg)
        if original.entry_type not in {EntryType.CREDIT, EntryType.DEBIT}:
            msg = "only credit or debit entries can be reversed"
            raise ValidationError(msg)
        if original.status != EntryStatus.POSTED:
            msg = "entry is already reversed"
            raise ConflictError(msg)
        if has_existing_reversal:
            msg = "entry already has a reversal"
            raise ConflictError(msg)
        if already_refunded_minor > 0:
            msg = "cannot reverse a debit that has refunds; refund remaining amount instead"
            raise ConflictError(msg)

        entry = LedgerEntry.create(
            wallet_id=wallet.id,
            entry_type=EntryType.REVERSAL,
            amount_minor=original.amount_minor,
            currency=wallet.currency,
            actor_id=actor_id,
            correlation_id=correlation_id,
            related_entry_id=original.id,
            description=description,
        )

        if original.entry_type == EntryType.CREDIT:
            if wallet.available_balance_minor < entry.amount_minor:
                msg = "insufficient funds to reverse credit"
                raise InsufficientFundsError(msg)
            updated = wallet.with_balances(
                available_balance_minor=wallet.available_balance_minor - entry.amount_minor,
                pending_balance_minor=wallet.pending_balance_minor,
            )
        else:
            updated = wallet.with_balances(
                available_balance_minor=wallet.available_balance_minor + entry.amount_minor,
                pending_balance_minor=wallet.pending_balance_minor,
            )

        return PostingResult(
            wallet=updated,
            entry=entry,
            original_entry=original.mark_reversed(),
        )

    def place_hold(self, wallet: Wallet, *, amount_minor: int) -> Wallet:
        """Move funds from available to pending (authorization hold)."""
        self._assert_wallet_active(wallet)
        if amount_minor <= 0:
            msg = "hold amount_minor must be greater than 0"
            raise ValidationError(msg)
        if wallet.available_balance_minor < amount_minor:
            msg = (
                f"insufficient funds: available={wallet.available_balance_minor} "
                f"requested={amount_minor}"
            )
            raise InsufficientFundsError(msg)
        return wallet.with_balances(
            available_balance_minor=wallet.available_balance_minor - amount_minor,
            pending_balance_minor=wallet.pending_balance_minor + amount_minor,
        )

    def capture_hold(self, wallet: Wallet, *, amount_minor: int) -> Wallet:
        """Release held funds out of the wallet (settlement capture)."""
        self._assert_wallet_active(wallet)
        if amount_minor <= 0:
            msg = "capture amount_minor must be greater than 0"
            raise ValidationError(msg)
        if wallet.pending_balance_minor < amount_minor:
            msg = (
                f"insufficient held funds: pending={wallet.pending_balance_minor} "
                f"requested={amount_minor}"
            )
            raise InsufficientFundsError(msg)
        return wallet.with_balances(
            available_balance_minor=wallet.available_balance_minor,
            pending_balance_minor=wallet.pending_balance_minor - amount_minor,
        )

    def release_hold(self, wallet: Wallet, *, amount_minor: int) -> Wallet:
        """Return held funds to available balance."""
        self._assert_wallet_active(wallet)
        if amount_minor <= 0:
            msg = "release amount_minor must be greater than 0"
            raise ValidationError(msg)
        if wallet.pending_balance_minor < amount_minor:
            msg = (
                f"insufficient held funds: pending={wallet.pending_balance_minor} "
                f"requested={amount_minor}"
            )
            raise InsufficientFundsError(msg)
        return wallet.with_balances(
            available_balance_minor=wallet.available_balance_minor + amount_minor,
            pending_balance_minor=wallet.pending_balance_minor - amount_minor,
        )

    @staticmethod
    def _assert_wallet_active(wallet: Wallet) -> None:
        if wallet.status != WalletStatus.ACTIVE:
            msg = f"wallet must be active to post ledger entries (status={wallet.status})"
            raise ConflictError(msg)
