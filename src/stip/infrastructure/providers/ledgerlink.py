"""LedgerLink fictional provider adapter.

LedgerLink uses XML-ish JSON envelopes under ``/api/transfer`` with cents as strings,
and signs callbacks using ``X-LedgerLink-Signature`` over ``timestamp.body``.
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
    "QUEUED": ProviderPaymentStatus.PENDING,
    "COMPLETE": ProviderPaymentStatus.SUCCEEDED,
    "FAILED": ProviderPaymentStatus.FAILED,
    "DENIED": ProviderPaymentStatus.DECLINED,
    "REVERSED": ProviderPaymentStatus.SUCCEEDED,
}

_EVENT_MAP = {
    "TRANSFER_COMPLETE": ProviderEventType.PAYMENT_SUCCEEDED,
    "TRANSFER_FAILED": ProviderEventType.PAYMENT_FAILED,
    "TRANSFER_DENIED": ProviderEventType.PAYMENT_DECLINED,
    "TRANSFER_REVERSED": ProviderEventType.REFUND_SUCCEEDED,
}


class LedgerLinkAdapter:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        account_code: str,
        api_token: str,
        webhook_secret: str,
    ) -> None:
        self._client = client
        self._account_code = account_code
        self._api_token = api_token
        self._webhook_secret = webhook_secret

    @property
    def name(self) -> ProviderName:
        return ProviderName.LEDGERLINK

    def _headers(self, *, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {
            "X-LL-Account": self._account_code,
            "X-LL-Token": self._api_token,
        }
        if idempotency_key:
            headers["X-LL-Replay-Key"] = idempotency_key
        return headers

    async def create_payment(self, request: ProviderPaymentRequest) -> ProviderPaymentResult:
        payload = await send_json(
            self._client,
            method="POST",
            path="/api/transfer",
            json_body={
                "envelope": {
                    "cents": str(request.amount_minor),
                    "currencyCode": request.currency,
                    "clientTxnId": request.reference,
                    "tags": request.metadata,
                }
            },
            headers=self._headers(idempotency_key=request.idempotency_key),
        )
        return self._to_result(payload, fallback_reference=request.reference)

    async def get_payment(self, external_id: str) -> ProviderPaymentResult:
        payload = await send_json(
            self._client,
            method="GET",
            path=f"/api/transfer/{external_id}",
            headers=self._headers(),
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
            path=f"/api/transfer/{external_id}/reverse",
            json_body={"envelope": {"cents": str(amount_minor)}},
            headers=self._headers(idempotency_key=idempotency_key),
        )
        return self._to_result(payload, fallback_reference="")

    def verify_callback(self, *, headers: dict[str, str], body: bytes) -> bool:
        signature = header_get(headers, "x-ledgerlink-signature", "X-LedgerLink-Signature")
        timestamp = header_get(headers, "x-ledgerlink-timestamp", "X-LedgerLink-Timestamp")
        if not signature or not timestamp:
            return False
        signed = f"{timestamp}.".encode() + body
        return verify_hmac_sha256(secret=self._webhook_secret, body=signed, signature=signature)

    def parse_callback(self, *, headers: dict[str, str], body: bytes) -> ProviderCallbackEvent:
        _ = headers
        payload = parse_json_bytes(body)
        event_type_raw = str(payload.get("notificationType", ""))
        event_type = _EVENT_MAP.get(event_type_raw)
        if event_type is None:
            raise PermanentProviderError(f"unsupported ledgerlink event: {event_type_raw}")
        transfer = payload.get("transfer")
        if not isinstance(transfer, dict):
            raise PermanentProviderError("ledgerlink callback missing transfer object")
        status = _STATUS_MAP.get(str(transfer.get("resultCode", "")), ProviderPaymentStatus.FAILED)
        occurred_at = parse_iso_datetime(payload.get("notifiedAt"))
        return ProviderCallbackEvent(
            provider=self.name,
            event_id=str(payload.get("notificationId", "")),
            event_type=event_type,
            external_payment_id=str(transfer.get("transferId", "")),
            status=status,
            amount_minor=int(transfer.get("cents", 0)),
            currency=str(transfer.get("currencyCode", "USD")).upper(),
            occurred_at=occurred_at,
            raw=payload,
        )

    def _to_result(
        self,
        payload: dict[str, Any],
        *,
        fallback_reference: str,
    ) -> ProviderPaymentResult:
        envelope = payload.get("envelope")
        if not isinstance(envelope, dict):
            # some endpoints return the transfer object at the root
            envelope = payload
        status_raw = str(envelope.get("resultCode", ""))
        status = _STATUS_MAP.get(status_raw)
        if status is None:
            raise PermanentProviderError(f"unknown ledgerlink resultCode: {status_raw}")
        return ProviderPaymentResult(
            provider=self.name,
            external_id=str(envelope.get("transferId", "")),
            status=status,
            amount_minor=int(envelope.get("cents", 0)),
            currency=str(envelope.get("currencyCode", "USD")).upper(),
            reference=str(envelope.get("clientTxnId") or fallback_reference),
            raw=payload,
        )
