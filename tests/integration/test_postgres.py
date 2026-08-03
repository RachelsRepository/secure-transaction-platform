"""Integration tests requiring PostgreSQL.

Marked ``integration`` so default CI unit jobs can exclude them when needed.

Three-dependency readiness (PostgreSQL + Redis + Kafka) is covered by the
Compose-backed e2e suite — the lightweight integration CI job only provisions
PostgreSQL and Redis.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from stip.infrastructure.database import check_database_connection

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_database_accepts_connections(engine: AsyncEngine) -> None:
    result = await check_database_connection(engine)
    assert result == {"status": "up"}


@pytest.mark.asyncio
async def test_schema_includes_journal_tables(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' "
                "AND tablename IN ('journals','journal_postings','wallet_holds','payment_intents')"
            )
        )
        tables = {row[0] for row in result}
    assert tables == {"journals", "journal_postings", "wallet_holds", "payment_intents"}
