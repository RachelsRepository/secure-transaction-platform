"""NexusPay fictional provider adapter.

NexusPay uses REST paths under ``/v1/charges`` and signs webhooks with
``X-Nexus-Signature`` (hex HMAC-SHA256 of the raw body).
"""

from __future__ import annotations

from typing import Any

import httpx

from stip.domain.providers.models import (
    PermanentProviderError,
    ProviderCallbackEvent,
    ProviderEventType,
    ProviderName,
    ProviderPaymentRequest,
    ProviderPaymentResult,
    ProviderPaymentStatus,
)
from stip.infrastructure.providers.http import (
    header_get,
    parse_iso_datetime,
    parse_json_bytes,
    send_json,
    verify_hmac_sha256,
)

_STATUS_MAP = {
    "authorized": ProviderPaymentStatus.PENDING,
    "captured": ProviderPaymentStatus.SUCCEEDED,
    "failed": ProviderPaymentStatus.FAILED,
    "declined": ProviderPaymentStatus.DECLINED,
    "refunded": ProviderPaymentStatus.SUCCEEDED,
}

_EVENT_MAP = {
    "charge.captured": ProviderEventType.PAYMENT_SUCCEEDED,
    "charge.failed": ProviderEventType.PAYMENT_FAILED,
    "charge.declined": ProviderEventType.PAYMENT_DECLINED,
    "charge.refunded": ProviderEventType.REFUND_SUCCEEDED,
}


class NexusPayAdapter:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        api_key: str,
        webhook_secret: str,
    ) -> None:
        self._client = client
        self._api_key = api_key
        self._webhook_secret = webhook_secret

    @property
    def name(self) -> ProviderName:
        return ProviderName.NEXUSPAY

    async def create_payment(self, request: ProviderPaymentRequest) -> ProviderPaymentResult:
        payload = await send_json(
            self._client,
            method="POST",
            path="/v1/charges",
            json_body={
                "amount": request.amount_minor,
                "currency": request.currency.lower(),
                "merchant_ref": request.reference,
                "meta": request.metadata,
            },
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Idempotency-Key": request.idempotency_key,
            },
        )
        return self._to_result(payload, fallback_reference=request.reference)

    async def get_payment(self, external_id: str) -> ProviderPaymentResult:
        payload = await send_json(
            self._client,
            method="GET",
            path=f"/v1/charges/{external_id}",
            headers={"Authorization": f"Bearer {self._api_key}"},
        )
        return self._to_result(payload, fallback_reference="")

    async def refund_payment(
        self,
        *,
        external_id: str,
        amount_minor: int,
        idempotency_key: str,
    ) -> ProviderPaymentResult:
        payload = await send_json(
            self._client,
            method="POST",
            path=f"/v1/charges/{external_id}/refunds",
            json_body={"amount": amount_minor},
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Idempotency-Key": idempotency_key,
            },
        )
        return self._to_result(payload, fallback_reference="")

    def verify_callback(self, *, headers: dict[str, str], body: bytes) -> bool:
        signature = header_get(headers, "x-nexus-signature", "X-Nexus-Signature")
        if not signature:
            return False
        return verify_hmac_sha256(secret=self._webhook_secret, body=body, signature=signature)

    def parse_callback(self, *, headers: dict[str, str], body: bytes) -> ProviderCallbackEvent:
        _ = headers
        payload = parse_json_bytes(body)
        event_type_raw = str(payload.get("type", ""))
        event_type = _EVENT_MAP.get(event_type_raw)
        if event_type is None:
            raise PermanentProviderError(f"unsupported nexuspay event type: {event_type_raw}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise PermanentProviderError("nexuspay callback missing data object")
        status = _STATUS_MAP.get(str(data.get("status", "")), ProviderPaymentStatus.FAILED)
        occurred_at = parse_iso_datetime(payload.get("created_at"))
        return ProviderCallbackEvent(
            provider=self.name,
            event_id=str(payload.get("id", "")),
            event_type=event_type,
            external_payment_id=str(data.get("id", "")),
            status=status,
            amount_minor=int(data.get("amount", 0)),
            currency=str(data.get("currency", "USD")).upper(),
            occurred_at=occurred_at,
            raw=payload,
        )

    def _to_result(
        self,
        payload: dict[str, Any],
        *,
        fallback_reference: str,
    ) -> ProviderPaymentResult:
        status_raw = str(payload.get("status", ""))
        status = _STATUS_MAP.get(status_raw)
        if status is None:
            raise PermanentProviderError(f"unknown nexuspay status: {status_raw}")
        return ProviderPaymentResult(
            provider=self.name,
            external_id=str(payload.get("id", "")),
            status=status,
            amount_minor=int(payload.get("amount", 0)),
            currency=str(payload.get("currency", "USD")).upper(),
            reference=str(payload.get("merchant_ref") or fallback_reference),
            raw=payload,
        )
