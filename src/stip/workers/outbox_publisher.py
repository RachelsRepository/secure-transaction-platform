"""Outbox publisher worker process."""

from __future__ import annotations

import asyncio
import logging
import os

from aiokafka import AIOKafkaProducer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from stip.application.common.retry import RetryPolicy
from stip.application.messaging.outbox_publisher import PublishOutboxBatch
from stip.infrastructure.config import Settings, get_settings
from stip.infrastructure.database import create_engine, create_session_factory
from stip.infrastructure.logging import configure_logging
from stip.infrastructure.messaging.kafka_publisher import KafkaEventPublisher
from stip.infrastructure.persistence.outbox_repository import SqlAlchemyOutboxRepository

logger = logging.getLogger(__name__)
_HEALTH_PATH = "/tmp/stip-outbox-healthy"  # noqa: S108


def _touch_health() -> None:
    with open(_HEALTH_PATH, "w", encoding="utf-8") as handle:
        handle.write("ok")


def _clear_health() -> None:
    try:
        os.remove(_HEALTH_PATH)
    except FileNotFoundError:
        return


async def _wait_for_schema(engine: AsyncEngine, *, attempts: int = 60, delay: float = 1.0) -> None:
    """Block until required tables exist so the worker never crash-loops on empty DB."""
    for attempt in range(1, attempts + 1):
        try:
            async with engine.connect() as connection:
                result = await connection.execute(
                    text("SELECT to_regclass('public.outbox_messages')")
                )
                if result.scalar() is not None:
                    logger.info("outbox_schema_ready attempt=%s", attempt)
                    return
        except Exception:
            logger.warning("outbox_schema_wait_failed attempt=%s", attempt, exc_info=True)
        await asyncio.sleep(delay)
    msg = "outbox_messages table not available after waiting for migrations"
    raise RuntimeError(msg)


async def run_outbox_publisher(settings: Settings | None = None) -> None:
    resolved = settings or get_settings()
    configure_logging(
        log_level=resolved.log_level,
        json_logs=resolved.environment != "local",
    )
    if resolved.outbox_crash_after_ack_path:
        logger.warning(
            "outbox_fault_injection_armed path=%s",
            resolved.outbox_crash_after_ack_path,
        )
    engine = create_engine(
        resolved.database_url_str,
        pool_size=resolved.database_pool_size,
        max_overflow=resolved.database_max_overflow,
    )
    await _wait_for_schema(engine)
    session_factory = create_session_factory(engine)
    producer = AIOKafkaProducer(bootstrap_servers=resolved.kafka_bootstrap_servers)
    await producer.start()
    publisher = KafkaEventPublisher(producer)
    _touch_health()
    try:
        while True:
            published = await _publish_once(
                session_factory,
                publisher,
                batch_size=resolved.outbox_batch_size,
                max_publish_attempts=resolved.outbox_max_publish_attempts,
                crash_after_ack_path=resolved.outbox_crash_after_ack_path,
            )
            _touch_health()
            if published == 0:
                await asyncio.sleep(resolved.outbox_poll_interval_seconds)
    finally:
        await producer.stop()
        await engine.dispose()
        _clear_health()


async def _publish_once(
    session_factory: async_sessionmaker[AsyncSession],
    publisher: KafkaEventPublisher,
    *,
    batch_size: int,
    max_publish_attempts: int,
    crash_after_ack_path: str | None,
) -> int:
    async with session_factory() as session:
        use_case = PublishOutboxBatch(
            SqlAlchemyOutboxRepository(session),
            publisher,
            publish_retry=RetryPolicy(
                max_attempts=3,
                base_delay_seconds=0.05,
                max_delay_seconds=1.0,
                jitter=False,
            ),
            batch_size=batch_size,
            max_publish_attempts=max_publish_attempts,
            crash_after_ack_path=crash_after_ack_path,
        )
        published = await use_case.execute()
        await session.commit()
        if published:
            logger.info(
                "outbox_batch_published count=%s recovered_ambiguous_ok=true",
                published,
            )
        return published


def main() -> None:
    asyncio.run(run_outbox_publisher())


if __name__ == "__main__":
    main()
