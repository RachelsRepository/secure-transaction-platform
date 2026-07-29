"""Shared HTTP helpers for fictional provider adapters."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime
from typing import Any

import httpx

from stip.domain.providers.models import PermanentProviderError, TemporaryProviderError


def classify_http_error(
    status_code: int,
    body: str,
) -> TemporaryProviderError | PermanentProviderError:
    """Map HTTP status codes to temporary vs permanent provider failures."""
    if status_code in {408, 425, 429} or status_code >= 500:
        return TemporaryProviderError(f"provider temporary HTTP {status_code}: {body[:300]}")
    return PermanentProviderError(f"provider permanent HTTP {status_code}: {body[:300]}")


def header_get(headers: dict[str, str], *names: str) -> str | None:
    """Case-tolerant header lookup across common provider casing variants."""
    lowered = {key.lower(): value for key, value in headers.items()}
    for name in names:
        value = headers.get(name) or lowered.get(name.lower())
        if value:
            return value
    return None


def parse_json_bytes(body: bytes) -> dict[str, Any]:
    """Parse a JSON object from raw callback/webhook bytes."""
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PermanentProviderError("provider callback body is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise PermanentProviderError("provider callback JSON root must be an object")
    return payload


def parse_iso_datetime(value: object, *, default: datetime | None = None) -> datetime:
    """Parse an ISO-8601 timestamp, accepting a trailing ``Z``."""
    if value is None or value == "":
        return default or datetime.now(UTC)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise PermanentProviderError(f"invalid callback timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


async def send_json(
    client: httpx.AsyncClient,
    *,
    method: str,
    path: str,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Send a JSON HTTP request and return parsed JSON or raise classified errors."""
    try:
        response = await client.request(method, path, json=json_body, headers=headers)
    except httpx.TimeoutException as exc:
        raise TemporaryProviderError(f"provider timeout: {exc}") from exc
    except httpx.TransportError as exc:
        raise TemporaryProviderError(f"provider transport error: {exc}") from exc

    text = response.text
    if response.status_code >= 400:
        raise classify_http_error(response.status_code, text)

    if not text:
        return {}
    try:
        payload = response.json()
    except json.JSONDecodeError as exc:
        raise PermanentProviderError("provider returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise PermanentProviderError("provider JSON root must be an object")
    return payload


def sign_hmac_sha256(*, secret: str, body: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return digest


def verify_hmac_sha256(*, secret: str, body: bytes, signature: str) -> bool:
    expected = sign_hmac_sha256(secret=secret, body=body)
    return hmac.compare_digest(expected, signature)
