"""Fictional NexusPay-compatible HTTP provider for local Compose and e2e tests.

Deterministic scenarios are selected via ``merchant_ref`` / ``meta.scenario``:
  accepted, pending, settled, failed, delayed_callback, timeout, rate_limited,
  server_error, malformed, status_mismatch.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

WEBHOOK_SECRET = os.environ.get("STIP_NEXUSPAY_WEBHOOK_SECRET", "nexuspay-webhook-secret")
API_KEY = os.environ.get("STIP_NEXUSPAY_API_KEY", "nexuspay-test-key")
CALLBACK_URL = os.environ.get(
    "STIP_PROVIDER_CALLBACK_URL",
    "http://api:8000/v1/providers/nexuspay/callbacks",
)
DELAY_SECONDS = float(os.environ.get("STIP_PROVIDER_CALLBACK_DELAY_SECONDS", "0.5"))

app = FastAPI(title="STIP Fictional NexusPay", version="0.1.0")

_CHARGES: dict[str, dict[str, Any]] = {}
_IDEMPOTENCY: dict[str, str] = {}
_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()


class ChargeCreate(BaseModel):
    amount: int
    currency: str = "usd"
    merchant_ref: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)


class RefundCreate(BaseModel):
    amount: int


def _sign(body: bytes) -> str:
    return hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()


def _require_auth(authorization: str | None) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    if token != API_KEY:
        raise HTTPException(status_code=401, detail="invalid api key")


def _scenario_from(payload: ChargeCreate) -> str:
    meta_scenario = str(payload.meta.get("scenario", "")).strip().lower()
    if meta_scenario:
        return meta_scenario
    ref = payload.merchant_ref.lower()
    for name in (
        "timeout",
        "rate_limited",
        "server_error",
        "malformed",
        "status_mismatch",
        "delayed_callback",
        "failed",
        "pending",
        "settled",
        "accepted",
    ):
        if name in ref:
            return name
    return "settled"


def _spawn(coro: Any) -> None:
    task = asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


@app.get("/health")
@app.get("/health/live")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/v1/charges")
async def create_charge(
    payload: ChargeCreate,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> Any:
    _require_auth(authorization)
    if idempotency_key and idempotency_key in _IDEMPOTENCY:
        return _CHARGES[_IDEMPOTENCY[idempotency_key]]

    scenario = _scenario_from(payload)
    if scenario == "timeout":
        await asyncio.sleep(30)
    if scenario == "rate_limited":
        raise HTTPException(status_code=429, detail="slow down", headers={"Retry-After": "1"})
    if scenario == "server_error":
        raise HTTPException(status_code=500, detail="internal")
    if scenario == "malformed":
        return Response(content=b"not-json", media_type="text/plain", status_code=200)

    charge_id = f"nx_{uuid.uuid4().hex[:16]}"
    status = {
        "accepted": "authorized",
        "pending": "authorized",
        "settled": "authorized",
        "failed": "failed",
        "delayed_callback": "authorized",
        "status_mismatch": "authorized",
    }.get(scenario, "authorized")

    charge = {
        "id": charge_id,
        "status": status,
        "amount": payload.amount,
        "currency": payload.currency.lower(),
        "merchant_ref": payload.merchant_ref,
        "scenario": scenario,
        "created_at": datetime.now(UTC).isoformat(),
    }
    _CHARGES[charge_id] = charge
    if idempotency_key:
        _IDEMPOTENCY[idempotency_key] = charge_id

    if scenario in {"settled", "delayed_callback", "failed", "status_mismatch"}:
        delay = DELAY_SECONDS if scenario == "delayed_callback" else 0.05
        _spawn(_deliver_callback(charge_id, scenario=scenario, delay=delay))

    return charge


@app.get("/v1/charges/{charge_id}")
async def get_charge(
    charge_id: str,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_auth(authorization)
    charge = _CHARGES.get(charge_id)
    if charge is None:
        raise HTTPException(status_code=404, detail="not found")
    return charge


@app.post("/v1/charges/{charge_id}/refunds")
async def refund_charge(
    charge_id: str,
    payload: RefundCreate,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    _ = idempotency_key
    _require_auth(authorization)
    charge = _CHARGES.get(charge_id)
    if charge is None:
        raise HTTPException(status_code=404, detail="not found")
    charge["status"] = "refunded"
    charge["refunded_amount"] = payload.amount
    _spawn(_deliver_callback(charge_id, scenario="refunded", delay=0.05))
    return charge


@app.post("/v1/charges/{charge_id}/cancel")
async def cancel_charge(
    charge_id: str,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_auth(authorization)
    charge = _CHARGES.get(charge_id)
    if charge is None:
        raise HTTPException(status_code=404, detail="not found")
    charge["status"] = "failed"
    return charge


@app.post("/admin/mark-status/{charge_id}")
async def admin_mark_status(charge_id: str, request: Request) -> dict[str, Any]:
    """Set charge status without delivering a callback (reconciliation drills)."""
    body = await request.json()
    status = str(body.get("status", "captured")).lower()
    charge = _CHARGES.get(charge_id)
    if charge is None:
        raise HTTPException(status_code=404, detail="not found")
    charge["status"] = status
    return charge


@app.post("/admin/deliver-callback/{charge_id}")
async def admin_deliver_callback(
    charge_id: str,
    request: Request,
) -> dict[str, str]:
    """Manual callback trigger for chaos/e2e control."""
    body = await request.json()
    scenario = str(body.get("scenario", "settled"))
    invalid_sig = bool(body.get("invalid_signature", False))
    await _deliver_callback(charge_id, scenario=scenario, delay=0.0, invalid_signature=invalid_sig)
    return {"status": "queued"}


async def _deliver_callback(
    charge_id: str,
    *,
    scenario: str,
    delay: float,
    invalid_signature: bool = False,
) -> None:
    await asyncio.sleep(delay)
    charge = _CHARGES.get(charge_id)
    if charge is None:
        return

    if scenario == "failed":
        event_type = "charge.failed"
        charge["status"] = "failed"
        data_status = "failed"
    elif scenario == "refunded":
        event_type = "charge.refunded"
        data_status = "refunded"
    elif scenario == "status_mismatch":
        event_type = "charge.captured"
        charge["status"] = "authorized"
        data_status = "captured"
    else:
        event_type = "charge.captured"
        charge["status"] = "captured"
        data_status = "captured"

    event = {
        "id": f"evt_{uuid.uuid4().hex[:12]}",
        "type": event_type,
        "created_at": datetime.now(UTC).isoformat(),
        "data": {
            "id": charge_id,
            "status": data_status,
            "amount": charge["amount"],
            "currency": charge["currency"],
        },
    }
    raw = json.dumps(event, separators=(",", ":")).encode()
    signature = "deadbeef" if invalid_signature else _sign(raw)
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(
                CALLBACK_URL,
                content=raw,
                headers={
                    "content-type": "application/json",
                    "X-Nexus-Signature": signature,
                },
            )
    except Exception:
        logger.exception("fictional_provider_callback_failed charge_id=%s", charge_id)


def main() -> None:
    import uvicorn

    host = os.environ.get("STIP_PROVIDER_HOST", "0.0.0.0")  # noqa: S104 — Compose bind
    port = int(os.environ.get("STIP_PROVIDER_PORT", "8090"))
    uvicorn.run("stip.fictional_provider.app:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()
