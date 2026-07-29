"""Kafka consumer loop with reliable dispatch (retry + DLQ)."""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence

from aiokafka import AIOKafkaConsumer

from stip.application.messaging.dispatcher import ReliableEventDispatcher
from stip.domain.events.models import DomainEvent

logger = logging.getLogger(__name__)


class KafkaEventConsumerWorker:
    """Consumes ``stip.transactions`` and dispatches to one or more handlers."""

    def __init__(
        self,
        consumer: AIOKafkaConsumer,
        dispatchers: Sequence[ReliableEventDispatcher],
    ) -> None:
        self._consumer = consumer
        self._dispatchers = list(dispatchers)

    async def stop(self) -> None:
        await self._consumer.stop()

    async def run_forever(self) -> None:
        async for message in self._consumer:
            try:
                payload = json.loads(message.value.decode("utf-8"))
                event = DomainEvent.from_message(payload)
            except Exception:
                logger.exception("kafka_message_decode_failed offset=%s", message.offset)
                await self._consumer.commit()
                continue

            for dispatcher in self._dispatchers:
                await dispatcher.dispatch(event)

            await self._consumer.commit()
            logger.info(
                "kafka_message_processed event_id=%s handlers=%s",
                event.event_id,
                [dispatcher.handler_name for dispatcher in self._dispatchers],
            )
