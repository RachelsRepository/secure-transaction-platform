"""Outbox publisher application service."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from stip.application.common.retry import RetryPolicy, with_retries
from stip.application.messaging.constants import OUTBOX_PUBLISHER_GROUP
from stip.application.messaging.ports import EventPublisher, OutboxRepository
from stip.domain.events.models import DomainEvent
from stip.domain.exceptions import TemporaryError

logger = logging.getLogger(__name__)


class TemporaryPublishError(TemporaryError):
    """Retryable outbox → broker publish failure."""


class PublishOutboxBatch:
    """Relay unpublished outbox rows to the event broker (at-least-once)."""

    def __init__(
        self,
        outbox: OutboxRepository,
        publisher: EventPublisher,
        *,
        publish_retry: RetryPolicy | None = None,
        batch_size: int = 100,
        max_publish_attempts: int = 10,
    ) -> None:
        self._outbox = outbox
        self._publisher = publisher
        self._publish_retry = publish_retry or RetryPolicy(
            max_attempts=3,
            base_delay_seconds=0.05,
            max_delay_seconds=1.0,
            jitter=False,
        )
        self._batch_size = batch_size
        self._max_publish_attempts = max_publish_attempts

    async def execute(self) -> int:
        messages = await self._outbox.list_unpublished(limit=self._batch_size)
        published = 0
        for message in messages:
            if message.publish_attempts >= self._max_publish_attempts:
                logger.error(
                    "outbox_publish_abandoned message_id=%s attempts=%s",
                    message.id,
                    message.publish_attempts,
                )
                await self._publisher.publish_dlq(
                    original=message.event,
                    error=message.last_error or "max publish attempts exceeded",
                    consumer_group=OUTBOX_PUBLISHER_GROUP,
                    attempts=message.publish_attempts,
                )
                await self._outbox.mark_published(
                    message.id,
                    published_at=datetime.now(UTC),
                )
                continue

            try:
                await with_retries(
                    _make_publish(self._publisher, message.event),
                    policy=self._publish_retry,
                    operation_name="outbox_publish",
                    provider="kafka",
                )
            except Exception as exc:
                await self._outbox.mark_publish_failure(message.id, error=str(exc))
                logger.warning(
                    "outbox_publish_failed message_id=%s error=%s",
                    message.id,
                    exc,
                )
                continue

            await self._outbox.mark_published(message.id, published_at=datetime.now(UTC))
            published += 1
        return published


def _make_publish(
    publisher: EventPublisher,
    event: DomainEvent,
) -> Callable[[], Awaitable[None]]:
    async def _publish() -> None:
        try:
            await publisher.publish(event)
        except TemporaryPublishError:
            raise
        except Exception as exc:
            raise TemporaryPublishError(str(exc)) from exc

    return _publish
