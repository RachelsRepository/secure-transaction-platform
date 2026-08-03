"""Unit tests for domain event construction and outbox publishing."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from stip.application.common.retry import RetryPolicy
from stip.application.messaging.constants import TRANSACTIONS_DLQ_TOPIC, TRANSACTIONS_TOPIC
from stip.application.messaging.dispatcher import ReliableEventDispatcher
from stip.application.messaging.handlers import (
    AnalyticsServiceHandler,
    NotificationServiceHandler,
    ReconciliationServiceHandler,
)
from stip.application.messaging.outbox_publisher import PublishOutboxBatch
from stip.domain.events.models import (
    DomainEvent,
    DomainEventType,
    events_for_ledger_entry,
)
from stip.domain.ledger.entry import EntryType, LedgerEntry
from stip.infrastructure.messaging.kafka_consumer import KafkaEventConsumerWorker
from stip.infrastructure.messaging.kafka_publisher import KafkaEventPublisher
from tests.fakes import InMemoryEventPublisher, InMemoryOutboxRepository, InMemoryProjection


def _entry(entry_type: EntryType, *, related=None) -> LedgerEntry:
    return LedgerEntry.create(
        wallet_id=uuid4(),
        entry_type=entry_type,
        amount_minor=500,
        currency="USD",
        actor_id=uuid4(),
        related_entry_id=related,
        description="test",
        now=datetime.now(UTC),
    )


def test_credit_emits_created_and_completed() -> None:
    events = events_for_ledger_entry(_entry(EntryType.CREDIT))
    assert [event.event_type for event in events] == [
        DomainEventType.TRANSACTION_CREATED,
        DomainEventType.TRANSACTION_COMPLETED,
    ]


def test_refund_emits_refund_completed() -> None:
    events = events_for_ledger_entry(_entry(EntryType.REFUND, related=uuid4()))
    assert len(events) == 1
    assert events[0].event_type == DomainEventType.REFUND_COMPLETED


def test_domain_event_round_trip() -> None:
    original = events_for_ledger_entry(_entry(EntryType.CREDIT))[0]
    restored = DomainEvent.from_message(original.to_message())
    assert restored.event_id == original.event_id
    assert restored.event_type == original.event_type
    assert restored.aggregate_id == original.aggregate_id
    assert restored.payload == original.payload
    assert restored.causation_id == original.causation_id
    assert restored.schema_version == 1
    assert original.to_message()["schema_version"] == 1


def test_domain_event_round_trip_without_causation() -> None:
    original = events_for_ledger_entry(_entry(EntryType.CREDIT))[0]
    message = original.to_message()
    message["causation_id"] = None
    restored = DomainEvent.from_message(message)
    assert restored.causation_id is None


@pytest.mark.asyncio
async def test_outbox_crash_after_ack_before_mark(tmp_path) -> None:
    outbox = InMemoryOutboxRepository()
    publisher = InMemoryEventPublisher()
    event = events_for_ledger_entry(_entry(EntryType.CREDIT))[0]
    await outbox.add(event)
    sentinel = tmp_path / "crash-after-ack"
    sentinel.write_text("armed")

    with pytest.raises(SystemExit) as crashed:
        # os._exit cannot be caught; use hook instead for unit coverage of path order.
        async def boom(evt):  # type: ignore[no-untyped-def]
            raise SystemExit(99)

        await PublishOutboxBatch(
            outbox,
            publisher,
            publish_retry=RetryPolicy(max_attempts=1, base_delay_seconds=0, jitter=False),
            after_ack_hook=boom,
        ).execute()

    assert crashed.value.code == 99
    assert len(publisher.published) == 1
    assert outbox.messages[0].published_at is None


@pytest.mark.asyncio
async def test_durable_idempotent_handler_suppresses_duplicates() -> None:
    from stip.application.messaging.idempotent_handler import DurableIdempotentHandler

    calls = {"n": 0}
    claimed: set[str] = set()

    class Inner:
        name = "notification-service"

        async def handle(self, event):  # type: ignore[no-untyped-def]
            calls["n"] += 1

    async def claim(**kwargs):  # type: ignore[no-untyped-def]
        key = f"{kwargs['consumer_name']}:{kwargs['event_id']}"
        if key in claimed:
            return False
        claimed.add(key)
        return True

    hits: list[str] = []
    handler = DurableIdempotentHandler(
        Inner(),
        claim=claim,
        on_duplicate=lambda name, eid: hits.append(f"{name}:{eid}"),
    )
    event = events_for_ledger_entry(_entry(EntryType.CREDIT))[1]
    await handler.handle(event)
    await handler.handle(event)
    assert calls["n"] == 1
    assert len(hits) == 1


@pytest.mark.asyncio
async def test_outbox_publisher_marks_published() -> None:
    outbox = InMemoryOutboxRepository()
    publisher = InMemoryEventPublisher()
    for event in events_for_ledger_entry(_entry(EntryType.DEBIT)):
        await outbox.add(event)

    published = await PublishOutboxBatch(
        outbox,
        publisher,
        publish_retry=RetryPolicy(max_attempts=1, base_delay_seconds=0, jitter=False),
    ).execute()

    assert published == 2
    assert len(publisher.published) == 2
    assert all(message.published_at is not None for message in outbox.messages)


@pytest.mark.asyncio
async def test_outbox_publisher_records_transient_failure() -> None:
    outbox = InMemoryOutboxRepository()

    class FlakyPublisher(InMemoryEventPublisher):
        async def publish(self, event):  # type: ignore[no-untyped-def]
            raise RuntimeError("broker down")

    flaky = FlakyPublisher()
    await outbox.add(events_for_ledger_entry(_entry(EntryType.CREDIT))[0])

    published = await PublishOutboxBatch(
        outbox,
        flaky,
        publish_retry=RetryPolicy(max_attempts=1, base_delay_seconds=0, jitter=False),
        max_publish_attempts=10,
    ).execute()

    assert published == 0
    assert outbox.messages[0].published_at is None
    assert outbox.messages[0].publish_attempts == 1
    assert outbox.messages[0].last_error == "broker down"


@pytest.mark.asyncio
async def test_outbox_publisher_retries_then_dlq_on_max_attempts() -> None:
    outbox = InMemoryOutboxRepository()

    class FlakyPublisher(InMemoryEventPublisher):
        async def publish(self, event):  # type: ignore[no-untyped-def]
            raise RuntimeError("broker down")

    flaky = FlakyPublisher()
    event = events_for_ledger_entry(_entry(EntryType.CREDIT))[0]
    message = await outbox.add(event)
    await outbox.mark_publish_failure(message.id, error="broker down")
    for _ in range(9):
        await outbox.mark_publish_failure(message.id, error="broker down")

    published = await PublishOutboxBatch(
        outbox,
        flaky,
        publish_retry=RetryPolicy(max_attempts=1, base_delay_seconds=0, jitter=False),
        max_publish_attempts=10,
    ).execute()

    assert published == 0
    assert len(flaky.dlq) == 1
    assert outbox.messages[0].published_at is not None


@pytest.mark.asyncio
async def test_consumer_handlers_and_dlq_on_failure() -> None:
    sink = InMemoryProjection()
    publisher = InMemoryEventPublisher()
    event = events_for_ledger_entry(_entry(EntryType.CREDIT))[1]  # completed
    retry = RetryPolicy(max_attempts=1, base_delay_seconds=0, jitter=False)

    await ReliableEventDispatcher(
        NotificationServiceHandler(sink),
        publisher,
        consumer_group="stip-notifications",
        retry_policy=retry,
    ).dispatch(event)
    await ReliableEventDispatcher(
        AnalyticsServiceHandler(sink),
        publisher,
        consumer_group="stip-analytics",
        retry_policy=retry,
    ).dispatch(event)
    await ReliableEventDispatcher(
        ReconciliationServiceHandler(sink),
        publisher,
        consumer_group="stip-reconciliation",
        retry_policy=retry,
    ).dispatch(event)

    assert len(sink.notifications) == 1
    assert len(sink.analytics) == 1
    assert len(sink.reconciliation) == 1

    class Boom:
        name = "boom"

        async def handle(self, event):  # type: ignore[no-untyped-def]
            raise RuntimeError("handler exploded")

    await ReliableEventDispatcher(
        Boom(),  # type: ignore[arg-type]
        publisher,
        consumer_group="stip-boom",
        retry_policy=RetryPolicy(max_attempts=2, base_delay_seconds=0, jitter=False),
    ).dispatch(event)
    assert len(publisher.dlq) == 1
    assert publisher.dlq[0]["consumer_group"] == "stip-boom"
    assert publisher.dlq[0]["attempts"] == 2


@pytest.mark.asyncio
async def test_handlers_ignore_unsupported_event_types() -> None:
    sink = InMemoryProjection()
    created = events_for_ledger_entry(_entry(EntryType.CREDIT))[0]
    await AnalyticsServiceHandler(sink).handle(created)
    await ReconciliationServiceHandler(sink).handle(created)
    assert sink.analytics == []
    assert sink.reconciliation == []

    await NotificationServiceHandler(sink).handle(created)
    assert len(sink.notifications) == 1


@pytest.mark.asyncio
async def test_kafka_publisher_sends_event_and_dlq() -> None:
    sent: list[tuple[object, ...]] = []

    class FakeProducer:
        async def send_and_wait(self, *args: object, **kwargs: object) -> None:
            sent.append((args, kwargs))

    publisher = KafkaEventPublisher(FakeProducer())  # type: ignore[arg-type]
    event = events_for_ledger_entry(_entry(EntryType.CREDIT))[0]
    await publisher.publish(event)
    await publisher.publish_dlq(
        original=event,
        error="boom",
        consumer_group="stip-notifications",
        attempts=3,
    )

    assert len(sent) == 2
    topic, body = sent[0][0][0], sent[0][0][1]
    assert topic == TRANSACTIONS_TOPIC
    assert json.loads(body.decode("utf-8"))["event_id"] == str(event.event_id)  # type: ignore[union-attr]

    dlq_topic, dlq_body = sent[1][0][0], sent[1][0][1]
    assert dlq_topic == TRANSACTIONS_DLQ_TOPIC
    envelope = json.loads(dlq_body.decode("utf-8"))  # type: ignore[union-attr]
    assert envelope["error"] == "boom"
    assert envelope["consumer_group"] == "stip-notifications"
    assert envelope["attempts"] == 3


@pytest.mark.asyncio
async def test_kafka_consumer_worker_dispatches_and_skips_bad_payload() -> None:
    event = events_for_ledger_entry(_entry(EntryType.CREDIT))[1]
    good = SimpleNamespace(value=json.dumps(event.to_message()).encode("utf-8"), offset=1)
    bad = SimpleNamespace(value=b"not-json", offset=2)

    class FakeConsumer:
        def __init__(self) -> None:
            self.committed = 0
            self.stopped = False
            self._messages = [bad, good]

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self._messages:
                raise StopAsyncIteration
            return self._messages.pop(0)

        async def commit(self) -> None:
            self.committed += 1

        async def stop(self) -> None:
            self.stopped = True

    sink = InMemoryProjection()
    publisher = InMemoryEventPublisher()
    consumer = FakeConsumer()
    worker = KafkaEventConsumerWorker(
        consumer,  # type: ignore[arg-type]
        [
            ReliableEventDispatcher(
                NotificationServiceHandler(sink),
                publisher,
                consumer_group="stip-notifications",
                retry_policy=RetryPolicy(max_attempts=1, base_delay_seconds=0, jitter=False),
            )
        ],
    )

    await worker.run_forever()
    await worker.stop()

    assert consumer.committed == 2
    assert consumer.stopped is True
    assert len(sink.notifications) == 1
