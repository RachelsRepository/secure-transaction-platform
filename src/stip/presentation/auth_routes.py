"""Auth token issuance HTTP routes (local/dev fictional client credentials)."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status

from stip.infrastructure.config import Settings
from stip.presentation.auth import (
    ALL_SCOPES,
    Scope,
    TokenRequest,
    TokenResponse,
    issue_access_token,
)

router = APIRouter(prefix="/auth", tags=["Auth"])


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


@router.post(
    "/token",
    response_model=TokenResponse,
    summary="Issue local development JWT",
    description=(
        "Exchange fictional client credentials for a JWT. "
        "Not a production IdP — intended for local Compose and automated tests. "
        "``tenant_id`` is the ownership boundary embedded in the token; "
        "request bodies never authorize cross-tenant access."
    ),
)
async def issue_token(
    body: TokenRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> TokenResponse:
    if (
        body.client_id != settings.auth_client_id
        or body.client_secret != settings.auth_client_secret
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid client credentials",
        )
    scopes: list[Scope] = []
    for raw in body.scopes:
        try:
            scopes.append(Scope(raw))
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"unknown scope: {raw}",
            ) from exc
    if not scopes:
        scopes = list(ALL_SCOPES)
    actor_id: UUID = body.actor_id or uuid4()
    tenant_id: UUID = body.tenant_id or actor_id
    token, ttl = issue_access_token(
        settings,
        subject=body.client_id,
        actor_id=actor_id,
        tenant_id=tenant_id,
        scopes=scopes,
    )
    return TokenResponse(
        access_token=token,
        expires_in=ttl,
        scopes=[scope.value for scope in scopes],
        tenant_id=tenant_id,
        actor_id=actor_id,
    )
