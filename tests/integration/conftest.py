"""Shared integration fixtures — PostgreSQL via testcontainers when available."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from stip.infrastructure.config import Settings, get_settings
from stip.infrastructure.database import Base, check_database_connection, create_engine


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    """Prefer testcontainers; fall back to localhost for CI service containers."""
    try:
        from testcontainers.community.postgres import PostgresContainer

        with PostgresContainer("postgres:16-alpine") as postgres:
            sync_url = postgres.get_connection_url()
            async_url = sync_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://")
            async_url = async_url.replace("postgresql://", "postgresql+asyncpg://")
            yield async_url
            return
    except Exception as exc:
        # Docker unavailable — fall back to localhost (CI service container).
        _ = exc
    yield "postgresql+asyncpg://stip:stip@localhost:5432/stip"


@pytest.fixture
def settings(postgres_url: str, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("STIP_DATABASE_URL", postgres_url)
    get_settings.cache_clear()
    return Settings(
        _env_file=None,
        environment="test",
        auth_enabled=False,
        rate_limit_enabled=False,
        debug=False,
        log_level="WARNING",
        database_url=postgres_url,
        redis_url="redis://localhost:6379/0",
    )


@pytest.fixture
async def engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    # Register ORM models on metadata for create_all fallback paths.
    from stip.infrastructure.persistence import (  # noqa: F401
        accounting_models,
        audit_model,
        consumer_idempotency_model,
        idempotency_model,
        ledger_model,
        outbox_model,
        provider_callback_model,
        wallet_model,
    )

    engine = create_engine(settings.database_url_str, pool_size=2, max_overflow=0)
    try:
        status = await check_database_connection(engine)
        if status["status"] != "up":
            pytest.skip("PostgreSQL is not available")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        yield engine
    finally:
        await engine.dispose()
        get_settings.cache_clear()
