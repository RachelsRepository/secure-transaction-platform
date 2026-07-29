# ADR 0005: Shared Retry Policy

- **Status:** Accepted
- **Date:** 2026-07-28

## Context

Provider HTTP calls and Kafka consumer/outbox publishing all need exponential backoff.
Duplicating `RetryPolicy` / `ConsumerRetryPolicy` created drift and a messaging→providers
import smell.

## Decision

- Place a single `RetryPolicy` + `with_retries` in `application/common/retry.py`
- Default `retry_on=TemporaryError` for provider/outbox temporary failures
- Consumers pass `retry_on=Exception` and publish DLQ envelopes on exhaustion
- Re-export from `application/providers/retry.py` for backward-compatible imports

## Consequences

- One place to tune backoff math and jitter
- Provider permanent errors never retry (they are not `TemporaryError`)
- Consumer DLQ remains an explicit application concern after retries exhaust
