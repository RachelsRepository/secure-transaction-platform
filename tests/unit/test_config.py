"""Unit tests for application settings."""

import pytest
from pydantic import ValidationError

from stip.infrastructure.config import Settings, get_settings


def test_default_settings_use_local_environment() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql+asyncpg://stip:stip@localhost:5432/stip",
        redis_url="redis://localhost:6379/0",
    )
    assert settings.environment == "local"
    assert settings.api_prefix == "/v1"
    assert settings.is_production is False
    assert "asyncpg" in settings.database_url_str


def test_api_prefix_requires_leading_slash() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            api_prefix="v1",
            database_url="postgresql+asyncpg://stip:stip@localhost:5432/stip",
            redis_url="redis://localhost:6379/0",
        )


def test_api_prefix_trailing_slash_is_stripped() -> None:
    settings = Settings(
        _env_file=None,
        api_prefix="/v1/",
        database_url="postgresql+asyncpg://stip:stip@localhost:5432/stip",
        redis_url="redis://localhost:6379/0",
    )
    assert settings.api_prefix == "/v1"


def test_invalid_database_url_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url="postgresql://stip:stip@localhost:5432/stip",
            redis_url="redis://localhost:6379/0",
        )


def test_invalid_redis_url_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url="postgresql+asyncpg://stip:stip@localhost:5432/stip",
            redis_url="http://localhost:6379/0",
        )


def test_redis_url_str_property() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql+asyncpg://stip:stip@localhost:5432/stip",
        redis_url="rediss://localhost:6379/0",
    )
    assert settings.redis_url_str.startswith("rediss://")


def test_get_settings_returns_cached_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("STIP_ENVIRONMENT", "test")
    monkeypatch.setenv(
        "STIP_DATABASE_URL",
        "postgresql+asyncpg://stip:stip@localhost:5432/stip",
    )
    monkeypatch.setenv("STIP_REDIS_URL", "redis://localhost:6379/0")

    first = get_settings()
    second = get_settings()
    assert first is second
    assert first.environment == "test"
    get_settings.cache_clear()
