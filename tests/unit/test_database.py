"""Unit tests for database helpers."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from stip.infrastructure.database import (
    check_database_connection,
    create_engine,
    create_session_factory,
)


@pytest.mark.asyncio
async def test_create_engine_and_session_factory() -> None:
    engine = create_engine(
        "postgresql+asyncpg://stip:stip@localhost:5432/stip",
        pool_size=1,
        max_overflow=0,
    )
    session_factory = create_session_factory(engine)
    assert session_factory.kw["expire_on_commit"] is False
    await engine.dispose()


@pytest.mark.asyncio
async def test_check_database_connection_up() -> None:
    connection = AsyncMock()
    connection.execute = AsyncMock()
    connection_cm = MagicMock()
    connection_cm.__aenter__ = AsyncMock(return_value=connection)
    connection_cm.__aexit__ = AsyncMock(return_value=None)

    engine = MagicMock()
    engine.connect = MagicMock(return_value=connection_cm)

    result = await check_database_connection(engine)
    assert result == {"status": "up"}
    connection.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_check_database_connection_down() -> None:
    engine = MagicMock()
    engine.connect = MagicMock(side_effect=RuntimeError("connection refused"))

    result = await check_database_connection(engine)
    assert result["status"] == "down"
    assert result["error"] == "RuntimeError"
