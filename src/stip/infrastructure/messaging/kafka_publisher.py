"""Kafka / Redpanda event publisher using aiokafka."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from aiokafka import AIOKafkaProducer

from stip.application.messaging.constants import TRANSACTIONS_DLQ_TOPIC, TRANSACTIONS_TOPIC
from stip.domain.events.models import DomainEvent

logger = logging.getLogger(__name__)


class KafkaEventPublisher:
    """Publishes domain events and DLQ envelopes to Kafka-compatible brokers."""

    def __init__(
        self,
        producer: AIOKafkaProducer,
        *,
        dlq_topic: str = TRANSACTIONS_DLQ_TOPIC,
    ) -> None:
        self._producer = producer
        self._dlq_topic = dlq_topic

    async def publish(self, event: DomainEvent) -> None:
        body = json.dumps(event.to_message()).encode("utf-8")
        await self._producer.send_and_wait(
            TRANSACTIONS_TOPIC,
            body,
            key=str(event.aggregate_id).encode("utf-8"),
            headers=[
                ("event_type", event.event_type.value.encode("utf-8")),
                ("event_id", str(event.event_id).encode("utf-8")),
                ("correlation_id", str(event.correlation_id).encode("utf-8")),
            ],
        )
        logger.info(
            "kafka_event_published topic=%s event_type=%s event_id=%s",
            TRANSACTIONS_TOPIC,
            event.event_type.value,
            event.event_id,
        )

    async def publish_dlq(
        self,
        *,
        original: DomainEvent,
        error: str,
        consumer_group: str,
        attempts: int,
    ) -> None:
        envelope: dict[str, Any] = {
            "failed_at": datetime.now(UTC).isoformat(),
            "consumer_group": consumer_group,
            "attempts": attempts,
            "error": error,
            "original_event": original.to_message(),
        }
        body = json.dumps(envelope).encode("utf-8")
        await self._producer.send_and_wait(
            self._dlq_topic,
            body,
            key=str(original.event_id).encode("utf-8"),
            headers=[
                ("consumer_group", consumer_group.encode("utf-8")),
                ("event_id", str(original.event_id).encode("utf-8")),
            ],
        )
        logger.error(
            "kafka_dlq_published topic=%s event_id=%s group=%s error=%s",
            self._dlq_topic,
            original.event_id,
            consumer_group,
            error,
        )
