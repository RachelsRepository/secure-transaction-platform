"""Alembic migration: double-entry accounts, journals, holds, payment intents."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260803_0005"
down_revision: str | None = "20260728_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ledger_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("account_type", sa.String(length=32), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("wallet_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code", name="uq_ledger_accounts_code"),
        sa.ForeignKeyConstraint(["wallet_id"], ["wallets.id"], ondelete="RESTRICT"),
    )
    op.create_index("ix_ledger_accounts_wallet_id", "ledger_accounts", ["wallet_id"])

    op.create_table(
        "journals",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reference", sa.String(length=128), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("total_debit_minor", sa.BigInteger(), nullable=False),
        sa.Column("total_credit_minor", sa.BigInteger(), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("total_debit_minor > 0", name="ck_journals_debit_positive"),
        sa.CheckConstraint(
            "total_debit_minor = total_credit_minor",
            name="ck_journals_balanced",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("transaction_id", name="uq_journals_transaction_id"),
    )

    op.create_table(
        "journal_postings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("journal_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.CheckConstraint("amount_minor > 0", name="ck_journal_postings_amount_positive"),
        sa.CheckConstraint(
            "direction IN ('debit', 'credit')",
            name="ck_journal_postings_direction",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["journal_id"], ["journals.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["account_id"], ["ledger_accounts.id"], ondelete="RESTRICT"),
    )
    op.create_index("ix_journal_postings_journal_id", "journal_postings", ["journal_id"])
    op.create_index("ix_journal_postings_account_id", "journal_postings", ["account_id"])

    op.create_table(
        "wallet_holds",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("wallet_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("captured_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("released_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("correlation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount_minor > 0", name="ck_wallet_holds_amount_positive"),
        sa.CheckConstraint("captured_minor >= 0", name="ck_wallet_holds_captured_nonneg"),
        sa.CheckConstraint("released_minor >= 0", name="ck_wallet_holds_released_nonneg"),
        sa.CheckConstraint(
            "captured_minor + released_minor <= amount_minor",
            name="ck_wallet_holds_allocation",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["wallet_id"], ["wallets.id"], ondelete="RESTRICT"),
    )
    op.create_index("ix_wallet_holds_wallet_id_status", "wallet_holds", ["wallet_id", "status"])

    op.create_table(
        "payment_intents",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("wallet_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("external_payment_id", sa.String(length=255), nullable=True),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("hold_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("ledger_entry_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("correlation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reference", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount_minor > 0", name="ck_payment_intents_amount_positive"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider",
            "external_payment_id",
            name="uq_payment_intents_provider_external",
        ),
        sa.ForeignKeyConstraint(["wallet_id"], ["wallets.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["hold_id"], ["wallet_holds.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["ledger_entry_id"],
            ["ledger_entries.id"],
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "ix_payment_intents_wallet_id_status",
        "payment_intents",
        ["wallet_id", "status"],
    )

    # Seed system accounts (USD). Multi-currency accounts are created on demand.
    op.execute(
        """
        INSERT INTO ledger_accounts (id, code, name, account_type, currency, wallet_id, created_at)
        VALUES
          ('a0000000-0000-4000-8000-000000000001', 'system:funding_clearing',
           'Funding clearing', 'asset', 'USD', NULL, now()),
          ('a0000000-0000-4000-8000-000000000002', 'system:provider_settlement',
           'Provider settlement', 'asset', 'USD', NULL, now()),
          ('a0000000-0000-4000-8000-000000000003', 'system:fee_revenue',
           'Fee revenue', 'revenue', 'USD', NULL, now())
        """
    )


def downgrade() -> None:
    op.drop_index("ix_payment_intents_wallet_id_status", table_name="payment_intents")
    op.drop_table("payment_intents")
    op.drop_index("ix_wallet_holds_wallet_id_status", table_name="wallet_holds")
    op.drop_table("wallet_holds")
    op.drop_index("ix_journal_postings_account_id", table_name="journal_postings")
    op.drop_index("ix_journal_postings_journal_id", table_name="journal_postings")
    op.drop_table("journal_postings")
    op.drop_table("journals")
    op.drop_index("ix_ledger_accounts_wallet_id", table_name="ledger_accounts")
    op.drop_table("ledger_accounts")
