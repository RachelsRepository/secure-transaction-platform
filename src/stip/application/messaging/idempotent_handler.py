"""Durable idempotent wrapper for consumer handlers."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from stip.application.messaging.ports import EventHandler
from stip.domain.events.models import DomainEvent

logger = logging.getLogger(__name__)


class DurableIdempotentHandler:
    """Apply handler side effects at most once per (consumer_name, event_id).

    Claim is persisted before the inner handler runs so a crash after the side
    effect but before Kafka offset commit still suppresses duplicates on
    redelivery. Concurrent claims for the same key are resolved by the unique
    constraint (only one claim succeeds).
    """

    def __init__(
        self,
        inner: EventHandler,
        *,
        claim: Callable[..., Awaitable[bool]],
        on_duplicate: Callable[[str, UUID], None] | None = None,
    ) -> None:
        self._inner = inner
        self._claim = claim
        self._on_duplicate = on_duplicate

    @property
    def name(self) -> str:
        return self._inner.name

    async def handle(self, event: DomainEvent) -> None:
        effect_key = f"{self.name}:{event.event_id}"
        claimed = await self._claim(
            consumer_name=self.name,
            event_id=event.event_id,
            aggregate_id=event.aggregate_id,
            event_type=event.event_type.value,
            effect_key=effect_key,
        )
        if not claimed:
            logger.info(
                "consumer_idempotency_hit consumer=%s event_id=%s aggregate_id=%s",
                self.name,
                event.event_id,
                event.aggregate_id,
            )
            if self._on_duplicate is not None:
                self._on_duplicate(self.name, event.event_id)
            return
        await self._inner.handle(event)
        logger.info(
            "consumer_effect_applied consumer=%s event_id=%s effect_key=%s",
            self.name,
            event.event_id,
            effect_key,
        )


def claim_adapter(repo: Any) -> Callable[..., Awaitable[bool]]:
    async def _claim(**kwargs: Any) -> bool:
        result = await repo.try_claim(**kwargs)
        return bool(result)

    return _claim
