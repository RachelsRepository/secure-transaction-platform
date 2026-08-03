"""Shared helpers for Compose e2e / chaos HTTP tests."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

ALL_SCOPES = [
    "wallet:read",
    "wallet:write",
    "wallet:credit",
    "wallet:debit",
    "wallet:transfer",
    "wallet:refund",
    "wallet:reversal",
    "wallet:hold",
    "provider:write",
    "admin",
]


def issue_token(
    client: httpx.Client,
    *,
    tenant_id: str | uuid.UUID | None = None,
    actor_id: str | uuid.UUID | None = None,
    scopes: list[str] | None = None,
) -> dict[str, Any]:
    """Issue a JWT and return access_token, tenant_id, actor_id."""
    resolved_tenant = str(tenant_id or uuid.uuid4())
    resolved_actor = str(actor_id or resolved_tenant)
    response = client.post(
        "/v1/auth/token",
        json={
            "client_id": "stip-local-client",
            "client_secret": "stip-local-secret",
            "scopes": scopes or ALL_SCOPES,
            "tenant_id": resolved_tenant,
            "actor_id": resolved_actor,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    return {
        "access_token": body["access_token"],
        "tenant_id": body["tenant_id"],
        "actor_id": body["actor_id"],
    }


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
