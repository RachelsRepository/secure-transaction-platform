"""Consumer handlers for transaction domain events."""

from __future__ import annotations

import logging
from typing import Any

from stip.application.messaging.ports import EventProjection
from stip.domain.events.models import DomainEvent, DomainEventType

logger = logging.getLogger(__name__)

_LIFECYCLE_EVENTS = frozenset(
    {
        DomainEventType.TRANSACTION_CREATED,
        DomainEventType.TRANSACTION_COMPLETED,
        DomainEventType.REFUND_COMPLETED,
    }
)
_TERMINAL_EVENTS = frozenset(
    {
        DomainEventType.TRANSACTION_COMPLETED,
        DomainEventType.REFUND_COMPLETED,
    }
)


class LoggingEventProjection:
    """Production sink that emits structured logs for each consumer channel."""

    async def record_notification(self, record: dict[str, Any]) -> None:
        logger.info("notification_emitted %s", record)

    async def record_analytics(self, record: dict[str, Any]) -> None:
        logger.info("analytics_recorded %s", record)

    async def record_reconciliation(self, record: dict[str, Any]) -> None:
        logger.info("reconciliation_checkpoint %s", record)


class NotificationServiceHandler:
    """Sends user/ops notifications for money-movement lifecycle events."""

    name = "notification-service"

    def __init__(self, sink: EventProjection) -> None:
        self._sink = sink

    async def handle(self, event: DomainEvent) -> None:
        if event.event_type not in _LIFECYCLE_EVENTS:
            return
        record = {
            "channel": "notification",
            "event_type": event.event_type.value,
            "transaction_id": event.payload.get("transaction_id"),
            "wallet_id": event.payload.get("wallet_id"),
            "amount_minor": event.payload.get("amount_minor"),
        }
        await self._sink.record_notification(record)


class AnalyticsServiceHandler:
    """Records analytics metrics for completed money movements."""

    name = "analytics-service"

    def __init__(self, sink: EventProjection) -> None:
        self._sink = sink

    async def handle(self, event: DomainEvent) -> None:
        if event.event_type not in _TERMINAL_EVENTS:
            return
        record = {
            "channel": "analytics",
            "event_type": event.event_type.value,
            "transaction_id": event.payload.get("transaction_id"),
            "entry_type": event.payload.get("entry_type"),
            "amount_minor": event.payload.get("amount_minor"),
            "currency": event.payload.get("currency"),
        }
        await self._sink.record_analytics(record)


class ReconciliationServiceHandler:
    """Queues reconciliation checkpoints for completed/refunded transactions."""

    name = "reconciliation-service"

    def __init__(self, sink: EventProjection) -> None:
        self._sink = sink

    async def handle(self, event: DomainEvent) -> None:
        if event.event_type not in _TERMINAL_EVENTS:
            return
        record = {
            "channel": "reconciliation",
            "event_type": event.event_type.value,
            "transaction_id": event.payload.get("transaction_id"),
            "wallet_id": event.payload.get("wallet_id"),
            "related_entry_id": event.payload.get("related_entry_id"),
        }
        await self._sink.record_reconciliation(record)
