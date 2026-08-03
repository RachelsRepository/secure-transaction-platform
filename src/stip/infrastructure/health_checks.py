"""Dependency health checks with short timeouts."""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from stip.infrastructure.database import check_database_connection


async def check_redis(redis: Redis[bytes], *, timeout_seconds: float = 2.0) -> dict[str, Any]:
    try:
        await asyncio.wait_for(redis.ping(), timeout=timeout_seconds)
        return {"status": "up"}
    except Exception as exc:
        return {"status": "down", "error": type(exc).__name__}


async def check_kafka(
    bootstrap_servers: str,
    *,
    timeout_seconds: float = 3.0,
) -> dict[str, Any]:
    """Best-effort TCP reachability of the first Kafka bootstrap host:port."""
    host_port = bootstrap_servers.split(",")[0].strip()
    if "://" in host_port:
        host_port = host_port.split("://", 1)[1]
    if ":" not in host_port:
        return {"status": "down", "error": "InvalidBootstrap"}
    host, port_s = host_port.rsplit(":", 1)
    try:
        port = int(port_s)
    except ValueError:
        return {"status": "down", "error": "InvalidBootstrap"}

    writer = None
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port),
            timeout=timeout_seconds,
        )
        return {"status": "up"}
    except Exception as exc:
        return {"status": "down", "error": type(exc).__name__}
    finally:
        if writer is not None:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()


async def check_all_dependencies(
    *,
    engine: AsyncEngine,
    redis: Redis[bytes] | None,
    kafka_bootstrap_servers: str,
) -> dict[str, dict[str, Any]]:
    database = await check_database_connection(engine)
    if redis is None:
        redis_status: dict[str, Any] = {"status": "down", "error": "NotConfigured"}
    else:
        redis_status = await check_redis(redis)
    kafka = await check_kafka(kafka_bootstrap_servers)
    return {"database": database, "redis": redis_status, "kafka": kafka}
