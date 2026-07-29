"""Kafka consumers for notification, analytics, and reconciliation services."""

from __future__ import annotations

import asyncio
import logging

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer

from stip.application.common.retry import RetryPolicy
from stip.application.messaging.constants import (
    ANALYTICS_GROUP,
    NOTIFICATIONS_GROUP,
    RECONCILIATION_GROUP,
)
from stip.application.messaging.dispatcher import ReliableEventDispatcher
from stip.application.messaging.handlers import (
    AnalyticsServiceHandler,
    LoggingEventProjection,
    NotificationServiceHandler,
    ReconciliationServiceHandler,
)
from stip.application.messaging.ports import EventProjection
from stip.domain.events.models import TRANSACTIONS_TOPIC
from stip.infrastructure.config import Settings, get_settings
from stip.infrastructure.logging import configure_logging
from stip.infrastructure.messaging.kafka_consumer import KafkaEventConsumerWorker
from stip.infrastructure.messaging.kafka_publisher import KafkaEventPublisher

logger = logging.getLogger(__name__)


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

    producer = AIOKafkaProducer(bootstrap_servers=resolved.kafka_bootstrap_servers)
    await producer.start()
    publisher = KafkaEventPublisher(producer)

    # Separate consumer groups so each service receives every event (fan-out).
    workers = [
        await _build_worker(
            bootstrap=resolved.kafka_bootstrap_servers,
            group_id=NOTIFICATIONS_GROUP,
            dispatcher=ReliableEventDispatcher(
                NotificationServiceHandler(projection),
                publisher,
                consumer_group=NOTIFICATIONS_GROUP,
                retry_policy=retry,
            ),
        ),
        await _build_worker(
            bootstrap=resolved.kafka_bootstrap_servers,
            group_id=ANALYTICS_GROUP,
            dispatcher=ReliableEventDispatcher(
                AnalyticsServiceHandler(projection),
                publisher,
                consumer_group=ANALYTICS_GROUP,
                retry_policy=retry,
            ),
        ),
        await _build_worker(
            bootstrap=resolved.kafka_bootstrap_servers,
            group_id=RECONCILIATION_GROUP,
            dispatcher=ReliableEventDispatcher(
                ReconciliationServiceHandler(projection),
                publisher,
                consumer_group=RECONCILIATION_GROUP,
                retry_policy=retry,
            ),
        ),
    ]

    try:
        await asyncio.gather(*(worker.run_forever() for worker in workers))
    finally:
        for worker in workers:
            await worker.stop()
        await producer.stop()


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
