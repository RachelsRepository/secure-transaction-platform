"""Unit tests for provider retry policy and failure classification."""

import httpx
import pytest

from stip.application.providers.retry import RetryPolicy, with_retries
from stip.domain.providers.models import PermanentProviderError, TemporaryProviderError
from stip.infrastructure.providers.http import classify_http_error, send_json


def test_retry_policy_delay_without_jitter() -> None:
    policy = RetryPolicy(
        max_attempts=3,
        base_delay_seconds=0.1,
        max_delay_seconds=1.0,
        jitter=False,
    )
    assert policy.delay_for_attempt(1) == pytest.approx(0.1)
    assert policy.delay_for_attempt(2) == pytest.approx(0.2)
    assert policy.delay_for_attempt(3) == pytest.approx(0.4)


def test_classify_http_error_temporary_vs_permanent() -> None:
    assert isinstance(classify_http_error(503, "down"), TemporaryProviderError)
    assert isinstance(classify_http_error(429, "slow"), TemporaryProviderError)
    assert isinstance(classify_http_error(400, "bad"), PermanentProviderError)
    assert isinstance(classify_http_error(404, "missing"), PermanentProviderError)


@pytest.mark.asyncio
async def test_with_retries_retries_temporary_then_succeeds() -> None:
    attempts = {"count": 0}

    async def flaky() -> str:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise TemporaryProviderError("try again")
        return "ok"

    policy = RetryPolicy(max_attempts=3, base_delay_seconds=0, max_delay_seconds=0, jitter=False)
    result = await with_retries(
        flaky,
        policy=policy,
        operation_name="flaky",
        provider="test",
    )
    assert result == "ok"
    assert attempts["count"] == 3


@pytest.mark.asyncio
async def test_with_retries_does_not_retry_permanent() -> None:
    attempts = {"count": 0}

    async def permanent() -> str:
        attempts["count"] += 1
        raise PermanentProviderError("nope")

    policy = RetryPolicy(max_attempts=5, base_delay_seconds=0, max_delay_seconds=0, jitter=False)
    with pytest.raises(PermanentProviderError):
        await with_retries(
            permanent,
            policy=policy,
            operation_name="permanent",
            provider="test",
        )
    assert attempts["count"] == 1


@pytest.mark.asyncio
async def test_send_json_maps_timeout_to_temporary() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="https://example.test") as client:
        with pytest.raises(TemporaryProviderError):
            await send_json(client, method="GET", path="/x")
