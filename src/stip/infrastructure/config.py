"""Application configuration loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDER_FRAGMENTS = (
    "change-me",
    "local-dev-only",
    "test-key",
    "test-secret",
    "placeholder",
    "example",
)


class Settings(BaseSettings):
    """Runtime settings for the STIP API and workers.

    All fields are prefixed with ``STIP_`` when read from the environment.
    Secrets should be injected via environment variables or an external secret
    store (AWS Secrets Manager, Vault, Kubernetes Secrets) mapped into env vars.
    """

    model_config = SettingsConfigDict(
        env_prefix="STIP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "stip"
    environment: Literal["local", "test", "staging", "production"] = "local"
    debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    api_prefix: str = "/v1"

    host: str = "0.0.0.0"
    port: int = 8000
    trusted_hosts: str = Field(
        default="*",
        description="Comma-separated hostnames; '*' only allowed outside production.",
    )

    database_url: str = Field(
        default="postgresql+asyncpg://stip:stip@localhost:5432/stip",
    )
    database_pool_size: int = Field(default=5, ge=1, le=100)
    database_max_overflow: int = Field(default=10, ge=0, le=100)

    redis_url: str = Field(default="redis://localhost:6379/0")

    # Auth (JWT). Production must set a strong secret via environment.
    auth_enabled: bool = True
    jwt_secret: str = Field(default="local-dev-only-change-me-stip-jwt-secret-32b")
    jwt_algorithm: str = Field(default="HS256")
    jwt_issuer: str = Field(default="stip-local")
    jwt_audience: str = Field(default="stip-api")
    jwt_expires_seconds: int = Field(default=3600, ge=60, le=86400)
    auth_client_id: str = Field(default="stip-local-client")
    auth_client_secret: str = Field(default="stip-local-secret")

    # Rate limiting (Redis shared fixed window)
    rate_limit_enabled: bool = True
    rate_limit_requests_per_minute: int = Field(default=120, ge=1, le=100000)
    rate_limit_mutation_per_minute: int = Field(default=30, ge=1, le=100000)
    rate_limit_auth_per_minute: int = Field(default=20, ge=1, le=100000)
    rate_limit_callback_per_minute: int = Field(default=120, ge=1, le=100000)
    # When Redis is unavailable: fail_closed rejects (503); fail_open allows with metrics.
    rate_limit_fail_closed: bool = True

    # Observability
    otel_enabled: bool = False
    otel_service_name: str = "stip"
    otel_exporter_endpoint: str | None = None

    # Provider HTTP client / retry policy
    provider_timeout_seconds: float = Field(default=5.0, gt=0, le=120)
    provider_max_attempts: int = Field(default=3, ge=1, le=10)
    provider_backoff_base_seconds: float = Field(default=0.05, ge=0)
    provider_backoff_max_seconds: float = Field(default=2.0, ge=0)

    # Fictional provider credentials / endpoints (local defaults)
    nexuspay_base_url: str = "https://api.nexuspay.test"
    nexuspay_api_key: str = "nexuspay-test-key"
    nexuspay_webhook_secret: str = "nexuspay-webhook-secret"

    orbitclear_base_url: str = "https://api.orbitclear.test"
    orbitclear_client_id: str = "orbit-client"
    orbitclear_client_secret: str = "orbit-secret"
    orbitclear_webhook_secret: str = "orbit-webhook-secret"

    ledgerlink_base_url: str = "https://api.ledgerlink.test"
    ledgerlink_account_code: str = "LL-ACCOUNT"
    ledgerlink_api_token: str = "ledgerlink-token"
    ledgerlink_webhook_secret: str = "ledgerlink-webhook-secret"

    # Kafka / outbox
    kafka_bootstrap_servers: str = "localhost:9092"
    outbox_poll_interval_seconds: float = Field(default=1.0, gt=0)
    outbox_batch_size: int = Field(default=100, ge=1, le=1000)
    outbox_max_publish_attempts: int = Field(default=10, ge=1, le=100)
    consumer_max_attempts: int = Field(default=3, ge=1, le=20)
    consumer_backoff_base_seconds: float = Field(default=0.05, ge=0)
    consumer_backoff_max_seconds: float = Field(default=1.0, ge=0)

    # Outbox fault injection (tests/local only). When the path exists, the
    # publisher crashes once after Kafka ack and before marking PUBLISHED.
    outbox_crash_after_ack_path: str | None = Field(
        default=None,
        description=(
            "Absolute path to a one-shot sentinel file. Absent or unset = disabled. "
            "Never set in production."
        ),
    )

    @field_validator("api_prefix")
    @classmethod
    def api_prefix_must_start_with_slash(cls, value: str) -> str:
        if not value.startswith("/"):
            msg = "api_prefix must start with '/'"
            raise ValueError(msg)
        return value.rstrip("/") or "/"

    @field_validator("database_url")
    @classmethod
    def database_url_must_use_asyncpg(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            msg = "database_url must start with 'postgresql+asyncpg://'"
            raise ValueError(msg)
        return value

    @field_validator("redis_url")
    @classmethod
    def redis_url_must_use_redis_scheme(cls, value: str) -> str:
        if not (value.startswith("redis://") or value.startswith("rediss://")):
            msg = "redis_url must start with 'redis://' or 'rediss://'"
            raise ValueError(msg)
        return value

    @field_validator("jwt_secret")
    @classmethod
    def jwt_secret_must_be_long_enough(cls, value: str) -> str:
        if len(value) < 32:
            msg = "jwt_secret must be at least 32 characters"
            raise ValueError(msg)
        return value

    @property
    def database_url_str(self) -> str:
        return self.database_url

    @property
    def redis_url_str(self) -> str:
        return self.redis_url

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def trusted_hosts_list(self) -> list[str]:
        return [part.strip() for part in self.trusted_hosts.split(",") if part.strip()]

    @model_validator(mode="after")
    def validate_production_safety(self) -> Self:
        if self.environment != "production":
            return self
        errors: list[str] = []
        if self.outbox_crash_after_ack_path:
            errors.append("outbox_crash_after_ack_path must be unset in production")
        if not self.auth_enabled:
            errors.append("auth_enabled must be true in production")
        if self.debug:
            errors.append("debug must be false in production")
        if "*" in self.trusted_hosts_list:
            errors.append("trusted_hosts must not include '*' in production")
        if _looks_placeholder(self.jwt_secret):
            errors.append("jwt_secret looks like a placeholder; set a strong secret")
        if _looks_placeholder(self.auth_client_secret):
            errors.append("auth_client_secret looks like a placeholder")
        if "stip:stip@" in self.database_url or "@localhost:" in self.database_url:
            errors.append("database_url must not use default local credentials in production")
        for name, secret in (
            ("nexuspay_webhook_secret", self.nexuspay_webhook_secret),
            ("orbitclear_webhook_secret", self.orbitclear_webhook_secret),
            ("ledgerlink_webhook_secret", self.ledgerlink_webhook_secret),
            ("nexuspay_api_key", self.nexuspay_api_key),
        ):
            if _looks_placeholder(secret) or len(secret) < 16:
                errors.append(f"{name} is missing, weak, or a placeholder")
        if errors:
            raise ValueError("; ".join(errors))
        return self


def _looks_placeholder(value: str) -> bool:
    lowered = value.lower()
    return any(fragment in lowered for fragment in _PLACEHOLDER_FRAGMENTS)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings singleton."""
    return Settings()
