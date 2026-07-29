"""OrbitClear fictional provider adapter.

OrbitClear uses ``/payments`` with amount as a decimal string in major units and
signs webhooks with ``Orbit-Signature`` = ``sha256=<hex>``.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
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
    "processing": ProviderPaymentStatus.PENDING,
    "settled": ProviderPaymentStatus.SUCCEEDED,
    "error": ProviderPaymentStatus.FAILED,
    "rejected": ProviderPaymentStatus.DECLINED,
    "returned": ProviderPaymentStatus.SUCCEEDED,
}

_EVENT_MAP = {
    "payment.settled": ProviderEventType.PAYMENT_SUCCEEDED,
    "payment.error": ProviderEventType.PAYMENT_FAILED,
    "payment.rejected": ProviderEventType.PAYMENT_DECLINED,
    "payment.returned": ProviderEventType.REFUND_SUCCEEDED,
}


def _minor_to_major(amount_minor: int) -> str:
    return f"{Decimal(amount_minor) / Decimal(100):.2f}"


def _major_to_minor(value: str | int | float) -> int:
    try:
        return int((Decimal(str(value)) * Decimal(100)).quantize(Decimal("1")))
    except (InvalidOperation, ValueError) as exc:
        raise PermanentProviderError(f"invalid orbitclear amount: {value}") from exc


class OrbitClearAdapter:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        client_id: str,
        client_secret: str,
        webhook_secret: str,
    ) -> None:
        self._client = client
        self._client_id = client_id
        self._client_secret = client_secret
        self._webhook_secret = webhook_secret

    @property
    def name(self) -> ProviderName:
        return ProviderName.ORBITCLEAR

    def _auth_headers(self, *, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {
            "X-Orbit-Client": self._client_id,
            "X-Orbit-Secret": self._client_secret,
        }
        if idempotency_key:
            headers["X-Orbit-Idempotency"] = idempotency_key
        return headers

    async def create_payment(self, request: ProviderPaymentRequest) -> ProviderPaymentResult:
        payload = await send_json(
            self._client,
            method="POST",
            path="/payments",
            json_body={
                "value": _minor_to_major(request.amount_minor),
                "ccy": request.currency,
                "externalReference": request.reference,
                "attributes": request.metadata,
            },
            headers=self._auth_headers(idempotency_key=request.idempotency_key),
        )
        return self._to_result(payload, fallback_reference=request.reference)

    async def get_payment(self, external_id: str) -> ProviderPaymentResult:
        payload = await send_json(
            self._client,
            method="GET",
            path=f"/payments/{external_id}",
            headers=self._auth_headers(),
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
            path=f"/payments/{external_id}/returns",
            json_body={"value": _minor_to_major(amount_minor)},
            headers=self._auth_headers(idempotency_key=idempotency_key),
        )
        return self._to_result(payload, fallback_reference="")

    def verify_callback(self, *, headers: dict[str, str], body: bytes) -> bool:
        signature = header_get(headers, "orbit-signature", "Orbit-Signature")
        if not signature:
            return False
        token = signature.removeprefix("sha256=").strip()
        return verify_hmac_sha256(secret=self._webhook_secret, body=body, signature=token)

    def parse_callback(self, *, headers: dict[str, str], body: bytes) -> ProviderCallbackEvent:
        _ = headers
        payload = parse_json_bytes(body)
        event_type_raw = str(payload.get("eventName", ""))
        event_type = _EVENT_MAP.get(event_type_raw)
        if event_type is None:
            raise PermanentProviderError(f"unsupported orbitclear event: {event_type_raw}")
        payment = payload.get("payment")
        if not isinstance(payment, dict):
            raise PermanentProviderError("orbitclear callback missing payment object")
        status = _STATUS_MAP.get(str(payment.get("state", "")), ProviderPaymentStatus.FAILED)
        occurred_at = parse_iso_datetime(payload.get("eventTime"))
        return ProviderCallbackEvent(
            provider=self.name,
            event_id=str(payload.get("eventId", "")),
            event_type=event_type,
            external_payment_id=str(payment.get("paymentId", "")),
            status=status,
            amount_minor=_major_to_minor(payment.get("value", "0")),
            currency=str(payment.get("ccy", "USD")).upper(),
            occurred_at=occurred_at,
            raw=payload,
        )

    def _to_result(
        self,
        payload: dict[str, Any],
        *,
        fallback_reference: str,
    ) -> ProviderPaymentResult:
        status_raw = str(payload.get("state", ""))
        status = _STATUS_MAP.get(status_raw)
        if status is None:
            raise PermanentProviderError(f"unknown orbitclear state: {status_raw}")
        return ProviderPaymentResult(
            provider=self.name,
            external_id=str(payload.get("paymentId", "")),
            status=status,
            amount_minor=_major_to_minor(payload.get("value", "0")),
            currency=str(payload.get("ccy", "USD")).upper(),
            reference=str(payload.get("externalReference") or fallback_reference),
            raw=payload,
        )
