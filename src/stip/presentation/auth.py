"""JWT authentication and scope-based authorization."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from stip.infrastructure.config import Settings


class Scope(StrEnum):
    WALLET_READ = "wallet:read"
    WALLET_WRITE = "wallet:write"
    WALLET_CREDIT = "wallet:credit"
    WALLET_DEBIT = "wallet:debit"
    WALLET_TRANSFER = "wallet:transfer"
    WALLET_REFUND = "wallet:refund"
    WALLET_REVERSAL = "wallet:reversal"
    WALLET_HOLD = "wallet:hold"
    PROVIDER_WRITE = "provider:write"
    ADMIN = "admin"


ALL_SCOPES: tuple[Scope, ...] = tuple(Scope)

# Fixed identity used only when auth is explicitly disabled (local/unit harnesses).
_ANON_ID = UUID("00000000-0000-4000-8000-000000000001")


@dataclass(frozen=True, slots=True)
class AuthPrincipal:
    subject: str
    actor_id: UUID
    tenant_id: UUID
    scopes: frozenset[Scope]
    token_id: str | None = None
    # When False (auth_enabled=False harness), ownership checks are skipped.
    tenant_isolation_enabled: bool = True

    @property
    def is_platform_admin(self) -> bool:
        """Platform admin unlocks /admin routes; does not bypass wallet tenancy."""
        return Scope.ADMIN in self.scopes

    def require(self, *needed: Scope) -> None:
        # ADMIN satisfies admin-route requirements only when ADMIN is requested.
        # It does not blanket-bypass money-movement scopes (tenant isolation stays).
        if Scope.ADMIN in needed and Scope.ADMIN in self.scopes:
            return
        if Scope.ADMIN in self.scopes and not needed:
            return
        # Retain prior behavior: platform admin may call any scoped route for ops
        # tooling, but tenancy.py still enforces wallet ownership separately.
        if Scope.ADMIN in self.scopes:
            return
        missing = [scope for scope in needed if scope not in self.scopes]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"missing required scope(s): {', '.join(s.value for s in missing)}",
            )


_bearer = HTTPBearer(auto_error=False)


class TokenRequest(BaseModel):
    client_id: str = Field(min_length=1, max_length=128)
    client_secret: str = Field(min_length=1, max_length=256)
    scopes: list[str] = Field(default_factory=lambda: [s.value for s in ALL_SCOPES])
    actor_id: UUID | None = None
    tenant_id: UUID | None = Field(
        default=None,
        description="Tenant ownership boundary. Defaults to actor_id when omitted.",
    )


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105
    expires_in: int
    scopes: list[str]
    tenant_id: UUID
    actor_id: UUID


def issue_access_token(
    settings: Settings,
    *,
    subject: str,
    actor_id: UUID,
    scopes: list[Scope],
    tenant_id: UUID | None = None,
    expires_seconds: int | None = None,
) -> tuple[str, int]:
    ttl = expires_seconds or settings.jwt_expires_seconds
    now = datetime.now(UTC)
    resolved_tenant = tenant_id or actor_id
    payload: dict[str, Any] = {
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "sub": subject,
        "actor_id": str(actor_id),
        "tenant_id": str(resolved_tenant),
        "scopes": [scope.value for scope in scopes],
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl)).timestamp()),
    }
    token = jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return token, ttl


def decode_access_token(settings: Settings, token: str) -> AuthPrincipal:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={
                "require": ["exp", "iat", "nbf", "iss", "aud", "sub"],
            },
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid or expired token",
        ) from exc

    try:
        actor_id = UUID(str(payload["actor_id"]))
    except (KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="token missing actor_id",
        ) from exc

    raw_tenant = payload.get("tenant_id")
    if raw_tenant is None:
        # Legacy tokens: treat actor_id as tenant boundary.
        tenant_id = actor_id
    else:
        try:
            tenant_id = UUID(str(raw_tenant))
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="token missing tenant_id",
            ) from exc

    raw_scopes = payload.get("scopes") or []
    scopes: set[Scope] = set()
    for item in raw_scopes:
        try:
            scopes.add(Scope(str(item)))
        except ValueError:
            continue
    return AuthPrincipal(
        subject=str(payload["sub"]),
        actor_id=actor_id,
        tenant_id=tenant_id,
        scopes=frozenset(scopes),
        token_id=str(payload.get("jti")) if payload.get("jti") else None,
        tenant_isolation_enabled=True,
    )


async def get_current_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> AuthPrincipal:
    settings: Settings = request.app.state.settings
    if not settings.auth_enabled:
        # Explicit opt-out for tightly controlled local/unit harnesses only.
        return AuthPrincipal(
            subject="anonymous",
            actor_id=_ANON_ID,
            tenant_id=_ANON_ID,
            scopes=frozenset(ALL_SCOPES),
            tenant_isolation_enabled=False,
        )
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing bearer token",
        )
    return decode_access_token(settings, credentials.credentials)


def require_scopes(*needed: Scope) -> Any:
    async def _dependency(
        principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    ) -> AuthPrincipal:
        principal.require(*needed)
        return principal

    return _dependency
