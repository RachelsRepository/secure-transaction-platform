"""Unit tests for fictional provider adapters using httpx MockTransport."""

import json

import httpx
import pytest

from stip.application.providers.retry import RetryPolicy
from stip.domain.providers.models import (
    PermanentProviderError,
    ProviderPaymentRequest,
    ProviderPaymentStatus,
    TemporaryProviderError,
)
from stip.infrastructure.providers.http import sign_hmac_sha256
from stip.infrastructure.providers.ledgerlink import LedgerLinkAdapter
from stip.infrastructure.providers.nexuspay import NexusPayAdapter
from stip.infrastructure.providers.orbitclear import OrbitClearAdapter
from stip.infrastructure.providers.retrying import RetryingPaymentProvider


def _request() -> ProviderPaymentRequest:
    return ProviderPaymentRequest(
        amount_minor=2500,
        currency="USD",
        reference="ref-1",
        idempotency_key="idem-1",
        metadata={"source": "test"},
    )


@pytest.mark.asyncio
async def test_nexuspay_create_and_callback() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/charges"
        return httpx.Response(
            200,
            json={
                "id": "ch_123",
                "status": "captured",
                "amount": 2500,
                "currency": "usd",
                "merchant_ref": "ref-1",
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://nexuspay.test",
    ) as client:
        adapter = NexusPayAdapter(client, api_key="key", webhook_secret="secret")
        result = await adapter.create_payment(_request())
        assert result.external_id == "ch_123"
        assert result.status == ProviderPaymentStatus.SUCCEEDED

        body = json.dumps(
            {
                "id": "evt_1",
                "type": "charge.captured",
                "created_at": "2026-07-28T12:00:00+00:00",
                "data": {
                    "id": "ch_123",
                    "status": "captured",
                    "amount": 2500,
                    "currency": "usd",
                },
            }
        ).encode()
        signature = sign_hmac_sha256(secret="secret", body=body)
        assert adapter.verify_callback(headers={"X-Nexus-Signature": signature}, body=body)
        event = adapter.parse_callback(headers={}, body=body)
        assert event.event_id == "evt_1"
        assert event.external_payment_id == "ch_123"


@pytest.mark.asyncio
async def test_orbitclear_amount_translation() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode())
        assert payload["value"] == "25.00"
        return httpx.Response(
            200,
            json={
                "paymentId": "pay_9",
                "state": "settled",
                "value": "25.00",
                "ccy": "USD",
                "externalReference": "ref-1",
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://orbitclear.test",
    ) as client:
        adapter = OrbitClearAdapter(
            client,
            client_id="c",
            client_secret="s",
            webhook_secret="wh",
        )
        result = await adapter.create_payment(_request())
        assert result.amount_minor == 2500
        assert result.external_id == "pay_9"


@pytest.mark.asyncio
async def test_ledgerlink_create_and_signed_callback() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "envelope": {
                    "transferId": "tr_77",
                    "resultCode": "COMPLETE",
                    "cents": "2500",
                    "currencyCode": "USD",
                    "clientTxnId": "ref-1",
                }
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://ledgerlink.test",
    ) as client:
        adapter = LedgerLinkAdapter(
            client,
            account_code="A",
            api_token="T",
            webhook_secret="secret",
        )
        result = await adapter.create_payment(_request())
        assert result.external_id == "tr_77"

        body = json.dumps(
            {
                "notificationId": "n-1",
                "notificationType": "TRANSFER_COMPLETE",
                "notifiedAt": "2026-07-28T12:00:00+00:00",
                "transfer": {
                    "transferId": "tr_77",
                    "resultCode": "COMPLETE",
                    "cents": 2500,
                    "currencyCode": "USD",
                },
            }
        ).encode()
        timestamp = "1710000000"
        signature = sign_hmac_sha256(
            secret="secret",
            body=f"{timestamp}.".encode() + body,
        )
        assert adapter.verify_callback(
            headers={
                "X-LedgerLink-Signature": signature,
                "X-LedgerLink-Timestamp": timestamp,
            },
            body=body,
        )


@pytest.mark.asyncio
async def test_retrying_provider_retries_temporary_http() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503, text="unavailable")
        return httpx.Response(
            200,
            json={
                "id": "ch_ok",
                "status": "captured",
                "amount": 2500,
                "currency": "usd",
                "merchant_ref": "ref-1",
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://nexuspay.test",
    ) as client:
        inner = NexusPayAdapter(client, api_key="k", webhook_secret="s")
        gateway = RetryingPaymentProvider(
            inner,
            RetryPolicy(max_attempts=3, base_delay_seconds=0, max_delay_seconds=0, jitter=False),
        )
        result = await gateway.create_payment(_request())
        assert result.external_id == "ch_ok"
        assert calls["n"] == 3


@pytest.mark.asyncio
async def test_permanent_failure_not_retried() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400, text="declined by risk")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://nexuspay.test",
    ) as client:
        gateway = RetryingPaymentProvider(
            NexusPayAdapter(client, api_key="k", webhook_secret="s"),
            RetryPolicy(max_attempts=5, base_delay_seconds=0, max_delay_seconds=0, jitter=False),
        )
        with pytest.raises(PermanentProviderError):
            await gateway.create_payment(_request())
        assert calls["n"] == 1


@pytest.mark.asyncio
async def test_temporary_exhaustion() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="down")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://nexuspay.test",
    ) as client:
        gateway = RetryingPaymentProvider(
            NexusPayAdapter(client, api_key="k", webhook_secret="s"),
            RetryPolicy(max_attempts=2, base_delay_seconds=0, max_delay_seconds=0, jitter=False),
        )
        with pytest.raises(TemporaryProviderError):
            await gateway.create_payment(_request())
