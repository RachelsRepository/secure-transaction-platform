"""Outbox publisher application service."""

from __future__ import annotations

import logging
import os
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

from stip.application.common.retry import RetryPolicy, with_retries
from stip.application.messaging.constants import OUTBOX_PUBLISHER_GROUP
from stip.application.messaging.ports import EventPublisher, OutboxRepository
from stip.domain.events.models import DomainEvent
from stip.domain.exceptions import TemporaryError

logger = logging.getLogger(__name__)


class TemporaryPublishError(TemporaryError):
    """Retryable outbox → broker publish failure."""


class PublishOutboxBatch:
    """Relay unpublished outbox rows to the event broker (at-least-once).

    Optional fault injection (disabled by default): when
    ``crash_after_ack_path`` points to an existing file, the publisher exits
    immediately after broker acknowledgment and *before* marking the outbox row
    published. The sentinel file is removed so the fault fires at most once.
    """

    def __init__(
        self,
        outbox: OutboxRepository,
        publisher: EventPublisher,
        *,
        publish_retry: RetryPolicy | None = None,
        batch_size: int = 100,
        max_publish_attempts: int = 10,
        crash_after_ack_path: str | None = None,
        after_ack_hook: Callable[[DomainEvent], Awaitable[None]] | None = None,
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
        self._crash_after_ack_path = crash_after_ack_path
        self._after_ack_hook = after_ack_hook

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

            # Injection point: after real broker ack, before DB mark published.
            if self._after_ack_hook is not None:
                await self._after_ack_hook(message.event)
            self._maybe_crash_after_ack(message)

            await self._outbox.mark_published(message.id, published_at=datetime.now(UTC))
            published += 1
            logger.info(
                "outbox_message_published message_id=%s event_id=%s aggregate_id=%s",
                message.id,
                message.event.event_id,
                message.event.aggregate_id,
            )
        return published

    def _maybe_crash_after_ack(self, message: object) -> None:
        path_raw = self._crash_after_ack_path
        if not path_raw:
            return
        path = Path(path_raw)
        if not path.exists():
            return
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.exception("outbox_fault_injection_unlink_failed path=%s", path)
        event = getattr(message, "event", None)
        logger.critical(
            "outbox_fault_injection_crash_after_ack message_id=%s event_id=%s "
            "aggregate_id=%s reason=ack_before_mark_published",
            getattr(message, "id", None),
            getattr(event, "event_id", None),
            getattr(event, "aggregate_id", None),
        )
        # Hard exit so the DB transaction cannot commit the PUBLISHED mark.
        os._exit(99)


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
