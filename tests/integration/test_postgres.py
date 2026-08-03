"""Integration tests requiring PostgreSQL.

Marked ``integration`` so default CI unit jobs can exclude them when needed.
"""

from __future__ import annotations

import os

import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from stip.infrastructure.config import Settings
from stip.infrastructure.database import check_database_connection
from stip.main import create_app

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_database_accepts_connections(engine: AsyncEngine) -> None:
    result = await check_database_connection(engine)
    assert result == {"status": "up"}


@pytest.mark.asyncio
async def test_readiness_with_live_dependencies(settings: Settings, engine: AsyncEngine) -> None:
    redis_urls = [
        os.environ.get("STIP_REDIS_URL", ""),
        "redis://localhost:16379/0",
        "redis://localhost:6379/0",
    ]
    redis: Redis | None = None
    for url in redis_urls:
        if not url:
            continue
        candidate = Redis.from_url(url, decode_responses=False)
        try:
            await candidate.ping()
            redis = candidate
            break
        except Exception:
            await candidate.aclose()
    if redis is None:
        pytest.skip("Redis not available for readiness integration test")

    app = create_app(
        settings=Settings(
            **{
                **settings.model_dump(),
                "_env_file": None,
                "kafka_bootstrap_servers": os.environ.get(
                    "STIP_KAFKA_BOOTSTRAP_SERVERS",
                    "localhost:19092",
                ),
            }
        )
    )
    app.state.engine = engine
    app.state.redis = redis

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/ready")
            body = response.json()
            assert response.status_code == 200, body
            assert body["status"] == "ok"
            assert body["checks"]["database"]["status"] == "up"
            assert body["checks"]["redis"]["status"] == "up"
            assert body["checks"]["kafka"]["status"] == "up"
    finally:
        await redis.aclose()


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
