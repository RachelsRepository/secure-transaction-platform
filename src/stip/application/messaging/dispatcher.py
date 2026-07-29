"""Reliable consumer dispatcher with retries and DLQ publishing."""

from __future__ import annotations

import logging

from stip.application.common.retry import RetryPolicy, with_retries
from stip.application.messaging.ports import EventHandler, EventPublisher
from stip.domain.events.models import DomainEvent

logger = logging.getLogger(__name__)


class ReliableEventDispatcher:
    """Invoke a handler with retry; on exhaustion publish to the DLQ topic."""

    def __init__(
        self,
        handler: EventHandler,
        publisher: EventPublisher,
        *,
        consumer_group: str,
        retry_policy: RetryPolicy | None = None,
    ) -> None:
        self._handler = handler
        self._publisher = publisher
        self._consumer_group = consumer_group
        self._retry = retry_policy or RetryPolicy(
            max_attempts=3,
            base_delay_seconds=0.05,
            max_delay_seconds=1.0,
            jitter=False,
        )

    @property
    def consumer_group(self) -> str:
        return self._consumer_group

    @property
    def handler_name(self) -> str:
        return self._handler.name

    async def dispatch(self, event: DomainEvent) -> None:
        try:
            await with_retries(
                lambda: self._handler.handle(event),
                policy=self._retry,
                operation_name=self._handler.name,
                provider=self._consumer_group,
                retry_on=Exception,
            )
        except Exception as exc:
            logger.exception(
                "consumer_handler_failed_to_dlq group=%s handler=%s event_id=%s",
                self._consumer_group,
                self._handler.name,
                event.event_id,
            )
            await self._publisher.publish_dlq(
                original=event,
                error=str(exc),
                consumer_group=self._consumer_group,
                attempts=self._retry.max_attempts,
            )
