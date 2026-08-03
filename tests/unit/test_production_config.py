"""Production configuration hardening tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from stip.infrastructure.config import Settings
from stip.infrastructure.logging import redact_sensitive_fields


def _prod_base(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "_env_file": None,
        "environment": "production",
        "debug": False,
        "auth_enabled": True,
        "trusted_hosts": "api.example.com",
        "jwt_secret": "production-grade-jwt-secret-value-32b-min!!",
        "auth_client_secret": "production-client-secret-value",
        "database_url": "postgresql+asyncpg://app:s3curePassw0rd@db.internal:5432/stip",
        "redis_url": "redis://redis.internal:6379/0",
        "nexuspay_api_key": "nexus-production-api-key-01",
        "nexuspay_webhook_secret": "nexus-production-webhook-secret",
        "orbitclear_webhook_secret": "orbit-production-webhook-secret",
        "ledgerlink_webhook_secret": "ledger-production-webhook-secret",
        "nexuspay_base_url": "https://nexus.internal",
    }
    values.update(overrides)
    return values


def test_valid_production_configuration() -> None:
    settings = Settings(**_prod_base())  # type: ignore[arg-type]
    assert settings.is_production
    assert settings.trusted_hosts_list == ["api.example.com"]


def test_production_rejects_placeholder_jwt() -> None:
    with pytest.raises(ValidationError):
        Settings(**_prod_base(jwt_secret="local-dev-only-change-me-stip-jwt-secret-32b"))  # type: ignore[arg-type]


def test_production_rejects_short_jwt() -> None:
    with pytest.raises(ValidationError):
        Settings(**_prod_base(jwt_secret="too-short"))  # type: ignore[arg-type]


def test_production_rejects_default_database_credentials() -> None:
    with pytest.raises(ValidationError):
        Settings(
            **_prod_base(
                database_url="postgresql+asyncpg://stip:stip@localhost:5432/stip",
            )
        )  # type: ignore[arg-type]


def test_production_rejects_wildcard_trusted_hosts() -> None:
    with pytest.raises(ValidationError):
        Settings(**_prod_base(trusted_hosts="*"))  # type: ignore[arg-type]


def test_production_rejects_auth_disabled() -> None:
    with pytest.raises(ValidationError):
        Settings(**_prod_base(auth_enabled=False))  # type: ignore[arg-type]


def test_production_rejects_debug() -> None:
    with pytest.raises(ValidationError):
        Settings(**_prod_base(debug=True))  # type: ignore[arg-type]


def test_production_rejects_outbox_crash_injection() -> None:
    with pytest.raises(ValidationError):
        Settings(**_prod_base(outbox_crash_after_ack_path="/var/stip-crash-sentinel"))  # type: ignore[arg-type]


def test_production_rejects_weak_webhook_secret() -> None:
    with pytest.raises(ValidationError):
        Settings(**_prod_base(nexuspay_webhook_secret="short"))  # type: ignore[arg-type]


def test_development_defaults_remain_usable() -> None:
    settings = Settings(
        _env_file=None,
        environment="local",
        database_url="postgresql+asyncpg://stip:stip@localhost:5432/stip",
        redis_url="redis://localhost:6379/0",
    )
    assert settings.auth_enabled is True
    assert settings.jwt_secret.startswith("local-dev-only")


def test_log_redaction_masks_secrets() -> None:
    event = redact_sensitive_fields(
        None,
        "info",
        {
            "event": "auth",
            "authorization": "Bearer abc.def",
            "database_url": "postgresql+asyncpg://u:p@h/db",
            "safe": "ok",
        },
    )
    assert event["authorization"] == "[REDACTED]"
    assert event["database_url"] == "[REDACTED]"
    assert event["safe"] == "ok"
