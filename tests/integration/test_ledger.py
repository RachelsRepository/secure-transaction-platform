"""Integration tests for atomic ledger posting against PostgreSQL."""

from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from stip.infrastructure.config import Settings
from stip.infrastructure.database import Base, check_database_connection, create_engine
from stip.infrastructure.persistence.audit_model import AuditLogModel
from stip.infrastructure.persistence.idempotency_model import IdempotencyKeyModel
from stip.infrastructure.persistence.ledger_model import LedgerEntryModel
from stip.main import create_app

pytestmark = pytest.mark.integration


@pytest.fixture
def settings(postgres_url: str) -> Settings:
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
    engine = create_engine(
        settings.database_url_str,
        pool_size=5,
        max_overflow=0,
    )
    try:
        status = await check_database_connection(engine)
        if status["status"] != "up":
            pytest.skip("PostgreSQL is not available")
        # Import models so metadata is complete.
        from stip.infrastructure.persistence import (  # noqa: F401
            audit_model,
            idempotency_model,
            ledger_model,
            wallet_model,
        )

        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
            await connection.run_sync(Base.metadata.create_all)
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


@pytest.fixture
async def client(
    settings: Settings,
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncClient]:
    app = create_app(settings=settings)
    app.state.engine = engine
    app.state.session_factory = session_factory
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as async_client:
        yield async_client


@pytest.mark.asyncio
async def test_atomic_credit_debit_and_audit(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    owner_id = str(uuid4())
    actor_id = str(uuid4())

    wallet_resp = await client.post(
        "/v1/wallets",
        json={"owner_id": owner_id, "currency": "USD"},
    )
    assert wallet_resp.status_code == 201
    wallet_id = wallet_resp.json()["id"]

    credit = await client.post(
        "/v1/transactions/credits",
        json={
            "wallet_id": wallet_id,
            "actor_id": actor_id,
            "amount_minor": 5000,
        },
        headers={"Idempotency-Key": "int-credit-1"},
    )
    assert credit.status_code == 201

    debit = await client.post(
        "/v1/transactions/debits",
        json={
            "wallet_id": wallet_id,
            "actor_id": actor_id,
            "amount_minor": 1500,
        },
        headers={"Idempotency-Key": "int-debit-1"},
    )
    assert debit.status_code == 201
    assert debit.json()["wallet_available_balance_minor"] == 3500

    async with session_factory() as session:
        entries = (
            await session.scalars(select(LedgerEntryModel).order_by(LedgerEntryModel.created_at))
        ).all()
        audits = (await session.scalars(select(AuditLogModel))).all()
        keys = (await session.scalars(select(IdempotencyKeyModel))).all()
        wallet_balance = await session.scalar(
            text("SELECT available_balance_minor FROM wallets WHERE id = :id"),
            {"id": wallet_id},
        )

    assert len(entries) == 2
    assert len(audits) == 2
    assert len(keys) == 2
    assert int(wallet_balance or 0) == 3500


@pytest.mark.asyncio
async def test_idempotent_http_replay_does_not_double_post(client: AsyncClient) -> None:
    owner_id = str(uuid4())
    actor_id = str(uuid4())
    wallet_id = (
        await client.post("/v1/wallets", json={"owner_id": owner_id, "currency": "USD"})
    ).json()["id"]

    payload = {
        "wallet_id": wallet_id,
        "actor_id": actor_id,
        "amount_minor": 100,
    }
    first = await client.post(
        "/v1/transactions/credits",
        json=payload,
        headers={"Idempotency-Key": "replay-key"},
    )
    second = await client.post(
        "/v1/transactions/credits",
        json=payload,
        headers={"Idempotency-Key": "replay-key"},
    )
    assert first.status_code == 201
    assert second.status_code == 201
    assert second.json()["idempotent_replay"] is True
    assert first.json()["id"] == second.json()["id"]
    assert second.json()["wallet_available_balance_minor"] == 100
