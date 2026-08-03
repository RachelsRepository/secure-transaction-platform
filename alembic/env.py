"""Alembic migration environment (async SQLAlchemy)."""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from stip.infrastructure.config import get_settings
from stip.infrastructure.database import Base

# Ensure ORM models are registered on Base.metadata before migrations run.
from stip.infrastructure.persistence.audit_model import AuditLogModel  # noqa: F401
from stip.infrastructure.persistence.consumer_idempotency_model import (  # noqa: F401
    ConsumerProcessedEventModel,
)
from stip.infrastructure.persistence.idempotency_model import IdempotencyKeyModel  # noqa: F401
from stip.infrastructure.persistence.ledger_model import LedgerEntryModel  # noqa: F401
from stip.infrastructure.persistence.outbox_model import OutboxMessageModel  # noqa: F401
from stip.infrastructure.persistence.provider_callback_model import (  # noqa: F401
    ProviderCallbackModel,
)
from stip.infrastructure.persistence.wallet_model import WalletModel  # noqa: F401
from stip.infrastructure.persistence.accounting_models import (  # noqa: F401
    JournalModel,
    JournalPostingModel,
    LedgerAccountModel,
    PaymentIntentModel,
    WalletHoldModel,
)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_url() -> str:
    return get_settings().database_url_str


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    context.configure(
        url=get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations in 'online' mode using an async engine."""
    configuration = config.get_section(config.config_ini_section) or {}
    configuration["sqlalchemy.url"] = get_url()

    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
