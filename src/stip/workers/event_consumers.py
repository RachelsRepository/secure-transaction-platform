"""Kafka consumers for notification, analytics, and reconciliation services."""

from __future__ import annotations

import asyncio
import logging
import os
from uuid import UUID

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from stip.application.common.retry import RetryPolicy
from stip.application.messaging.constants import (
    ANALYTICS_GROUP,
    NOTIFICATIONS_GROUP,
    RECONCILIATION_GROUP,
    TRANSACTIONS_TOPIC,
)
from stip.application.messaging.dispatcher import ReliableEventDispatcher
from stip.application.messaging.handlers import (
    AnalyticsServiceHandler,
    LoggingEventProjection,
    NotificationServiceHandler,
    ReconciliationServiceHandler,
)
from stip.application.messaging.idempotent_handler import DurableIdempotentHandler
from stip.application.messaging.ports import EventHandler, EventProjection
from stip.infrastructure.config import Settings, get_settings
from stip.infrastructure.database import create_engine, create_session_factory
from stip.infrastructure.logging import configure_logging
from stip.infrastructure.messaging.kafka_consumer import KafkaEventConsumerWorker
from stip.infrastructure.messaging.kafka_publisher import KafkaEventPublisher
from stip.infrastructure.persistence.consumer_idempotency_repository import (
    SqlAlchemyConsumerIdempotencyRepository,
)
from stip.presentation.metrics import (
    CONSUMER_DUPLICATE_DELIVERY,
    CONSUMER_IDEMPOTENCY_HIT,
)

logger = logging.getLogger(__name__)
_HEALTH_PATH = "/tmp/stip-consumers-healthy"  # noqa: S108


def _touch_health() -> None:
    with open(_HEALTH_PATH, "w", encoding="utf-8") as handle:
        handle.write("ok")


def _clear_health() -> None:
    try:
        os.remove(_HEALTH_PATH)
    except FileNotFoundError:
        return


def _on_duplicate(consumer_name: str, event_id: UUID) -> None:
    CONSUMER_IDEMPOTENCY_HIT.labels(consumer=consumer_name).inc()
    CONSUMER_DUPLICATE_DELIVERY.labels(consumer=consumer_name).inc()
    logger.info(
        "duplicate_event_delivery_suppressed consumer=%s event_id=%s",
        consumer_name,
        event_id,
    )


class SessionBoundIdempotentHandler:
    """Binds a durable idempotent handler to a fresh DB session per message."""

    def __init__(
        self,
        inner: EventHandler,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        self._inner = inner
        self._session_factory = session_factory
        self.name = inner.name

    async def handle(self, event) -> None:  # type: ignore[no-untyped-def]
        async with self._session_factory() as session:
            repo = SqlAlchemyConsumerIdempotencyRepository(session)

            async def claim(**kwargs: object) -> bool:
                return await repo.try_claim(**kwargs)  # type: ignore[arg-type]

            wrapped = DurableIdempotentHandler(
                self._inner,
                claim=claim,
                on_duplicate=_on_duplicate,
            )
            try:
                await wrapped.handle(event)
                await session.commit()
            except Exception:
                await session.rollback()
                raise


async def run_event_consumers(
    settings: Settings | None = None,
    *,
    sink: EventProjection | None = None,
) -> None:
    resolved = settings or get_settings()
    configure_logging(
        log_level=resolved.log_level,
        json_logs=resolved.environment != "local",
    )
    projection = sink or LoggingEventProjection()
    retry = RetryPolicy(
        max_attempts=resolved.consumer_max_attempts,
        base_delay_seconds=resolved.consumer_backoff_base_seconds,
        max_delay_seconds=resolved.consumer_backoff_max_seconds,
        jitter=False,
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

    def wrap(inner: EventHandler) -> SessionBoundIdempotentHandler:
        return SessionBoundIdempotentHandler(inner, session_factory)

    # Separate consumer groups so each service receives every event (fan-out).
    workers = [
        await _build_worker(
            bootstrap=resolved.kafka_bootstrap_servers,
            group_id=NOTIFICATIONS_GROUP,
            dispatcher=ReliableEventDispatcher(
                wrap(NotificationServiceHandler(projection)),
                publisher,
                consumer_group=NOTIFICATIONS_GROUP,
                retry_policy=retry,
            ),
        ),
        await _build_worker(
            bootstrap=resolved.kafka_bootstrap_servers,
            group_id=ANALYTICS_GROUP,
            dispatcher=ReliableEventDispatcher(
                wrap(AnalyticsServiceHandler(projection)),
                publisher,
                consumer_group=ANALYTICS_GROUP,
                retry_policy=retry,
            ),
        ),
        await _build_worker(
            bootstrap=resolved.kafka_bootstrap_servers,
            group_id=RECONCILIATION_GROUP,
            dispatcher=ReliableEventDispatcher(
                wrap(ReconciliationServiceHandler(projection)),
                publisher,
                consumer_group=RECONCILIATION_GROUP,
                retry_policy=retry,
            ),
        ),
    ]

    _touch_health()
    try:
        await asyncio.gather(*(worker.run_forever() for worker in workers))
    finally:
        for worker in workers:
            await worker.stop()
        await producer.stop()
        await engine.dispose()
        _clear_health()


async def _build_worker(
    *,
    bootstrap: str,
    group_id: str,
    dispatcher: ReliableEventDispatcher,
) -> KafkaEventConsumerWorker:
    consumer = AIOKafkaConsumer(
        TRANSACTIONS_TOPIC,
        bootstrap_servers=bootstrap,
        group_id=group_id,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    await consumer.start()
    logger.info("kafka_consumer_started group=%s topic=%s", group_id, TRANSACTIONS_TOPIC)
    return KafkaEventConsumerWorker(consumer, [dispatcher])


def main() -> None:
    asyncio.run(run_event_consumers())


if __name__ == "__main__":
    main()
