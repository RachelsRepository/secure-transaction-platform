"""Application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the STIP API and workers.

    All fields are prefixed with ``STIP_`` when read from the environment.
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

    database_url: str = Field(
        default="postgresql+asyncpg://stip:stip@localhost:5432/stip",
    )
    database_pool_size: int = Field(default=5, ge=1, le=100)
    database_max_overflow: int = Field(default=10, ge=0, le=100)

    redis_url: str = Field(default="redis://localhost:6379/0")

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

    @property
    def database_url_str(self) -> str:
        return self.database_url

    @property
    def redis_url_str(self) -> str:
        return self.redis_url

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings singleton."""
    return Settings()
