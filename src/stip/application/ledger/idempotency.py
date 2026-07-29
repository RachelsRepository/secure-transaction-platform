"""Idempotency helpers for ledger commands."""

from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import UUID


def canonicalize_idempotency_key(key: str) -> str:
    normalized = key.strip()
    if not normalized:
        msg = "idempotency_key must not be empty"
        raise ValueError(msg)
    if len(normalized) > 255:
        msg = "idempotency_key must be at most 255 characters"
        raise ValueError(msg)
    return normalized


def build_request_hash(payload: dict[str, Any]) -> str:
    """Stable SHA-256 over a canonical JSON representation of the request."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def posting_fingerprint(
    *,
    operation: str,
    wallet_id: UUID,
    actor_id: UUID,
    amount_minor: int,
    related_transaction_id: UUID | None,
    description: str | None,
) -> dict[str, Any]:
    return {
        "operation": operation,
        "wallet_id": str(wallet_id),
        "actor_id": str(actor_id),
        "amount_minor": amount_minor,
        "related_transaction_id": (
            str(related_transaction_id) if related_transaction_id is not None else None
        ),
        "description": description,
    }
