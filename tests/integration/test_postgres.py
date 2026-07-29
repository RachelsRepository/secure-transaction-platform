"""Integration tests requiring PostgreSQL.

Marked ``integration`` so default CI unit jobs can exclude them when needed.
"""

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from stip.infrastructure.config import Settings
from stip.infrastructure.database import check_database_connection, create_engine
from stip.main import create_app

pytestmark = pytest.mark.integration


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        debug=False,
        log_level="WARNING",
        database_url="postgresql+asyncpg://stip:stip@localhost:5432/stip",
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
        yield engine
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_database_accepts_connections(engine: AsyncEngine) -> None:
    result = await check_database_connection(engine)
    assert result == {"status": "up"}


@pytest.mark.asyncio
async def test_readiness_with_live_postgres(settings: Settings, engine: AsyncEngine) -> None:
    app = create_app(settings=settings)
    app.state.engine = engine

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
