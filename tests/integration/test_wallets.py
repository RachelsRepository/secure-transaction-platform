"""Integration tests for wallet persistence and HTTP API against PostgreSQL."""

from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from stip.infrastructure.config import Settings
from stip.infrastructure.database import Base, check_database_connection, create_engine
from stip.infrastructure.persistence.wallet_model import WalletModel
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
        pool_size=1,
        max_overflow=0,
    )
    try:
        status = await check_database_connection(engine)
        if status["status"] != "up":
            pytest.skip("PostgreSQL is not available")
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
async def test_wallet_repository_round_trip(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from stip.domain.wallets.wallet import Wallet
    from stip.infrastructure.persistence.wallet_repository import SqlAlchemyWalletRepository

    owner_id = uuid4()
    wallet = Wallet.create(owner_id=owner_id, currency="GBP")

    async with session_factory() as session:
        repo = SqlAlchemyWalletRepository(session)
        stored = await repo.add(wallet)
        fetched = await repo.get_by_id(stored.id)
        listed = await repo.list_by_owner(owner_id)

    assert fetched is not None
    assert fetched.currency == "GBP"
    assert len(listed) == 1
    assert listed[0].id == stored.id


@pytest.mark.asyncio
async def test_wallet_http_crud_against_postgres(client: AsyncClient) -> None:
    owner_id = str(uuid4())

    created = await client.post(
        "/v1/wallets",
        json={"owner_id": owner_id, "currency": "USD"},
    )
    assert created.status_code == 201
    wallet_id = created.json()["id"]

    second = await client.post(
        "/v1/wallets",
        json={"owner_id": owner_id, "currency": "EUR"},
    )
    assert second.status_code == 201

    listed = await client.get("/v1/wallets", params={"owner_id": owner_id})
    assert listed.status_code == 200
    assert listed.json()["count"] == 2

    frozen = await client.patch(f"/v1/wallets/{wallet_id}", json={"status": "frozen"})
    assert frozen.status_code == 200
    assert frozen.json()["status"] == "frozen"

    closed = await client.patch(f"/v1/wallets/{wallet_id}", json={"status": "closed"})
    assert closed.status_code == 200

    deleted = await client.delete(f"/v1/wallets/{wallet_id}")
    assert deleted.status_code == 204

    missing = await client.get(f"/v1/wallets/{wallet_id}")
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_wallets_table_exists(engine: AsyncEngine) -> None:
    assert WalletModel.__tablename__ == "wallets"
    async with engine.connect() as connection:
        table_names = await connection.run_sync(
            lambda sync_conn: sync_conn.dialect.get_table_names(sync_conn),
        )
    assert "wallets" in table_names
