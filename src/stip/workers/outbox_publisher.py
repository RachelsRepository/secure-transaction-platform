"""Outbox publisher worker process."""

from __future__ import annotations

import asyncio
import logging

from aiokafka import AIOKafkaProducer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from stip.application.common.retry import RetryPolicy
from stip.application.messaging.outbox_publisher import PublishOutboxBatch
from stip.infrastructure.config import Settings, get_settings
from stip.infrastructure.database import create_engine, create_session_factory
from stip.infrastructure.logging import configure_logging
from stip.infrastructure.messaging.kafka_publisher import KafkaEventPublisher
from stip.infrastructure.persistence.outbox_repository import SqlAlchemyOutboxRepository

logger = logging.getLogger(__name__)


async def run_outbox_publisher(settings: Settings | None = None) -> None:
    resolved = settings or get_settings()
    configure_logging(
        log_level=resolved.log_level,
        json_logs=resolved.environment != "local",
    )
    engine = create_engine(
        resolved.database_url_str,
        pool_size=resolved.database_pool_size,
        max_overflow=resolved.database_max_overflow,
    )
    session_factory = create_session_factory(engine)
    producer = AIOKafkaProducer(bootstrap_servers=resolved.kafka_bootstrap_servers)
    await producer.start()
    publisher = KafkaEventPublisher(producer)
    try:
        while True:
            published = await _publish_once(
                session_factory,
                publisher,
                batch_size=resolved.outbox_batch_size,
                max_publish_attempts=resolved.outbox_max_publish_attempts,
            )
            if published == 0:
                await asyncio.sleep(resolved.outbox_poll_interval_seconds)
    finally:
        await producer.stop()
        await engine.dispose()


async def _publish_once(
    session_factory: async_sessionmaker[AsyncSession],
    publisher: KafkaEventPublisher,
    *,
    batch_size: int,
    max_publish_attempts: int,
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
        )
        published = await use_case.execute()
        await session.commit()
        if published:
            logger.info("outbox_batch_published count=%s", published)
        return published


def main() -> None:
    asyncio.run(run_outbox_publisher())


if __name__ == "__main__":
    main()
