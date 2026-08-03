"""Structured logging configuration using structlog."""

from __future__ import annotations

import logging
import sys
from collections.abc import MutableMapping
from typing import Any

import structlog


def configure_logging(*, log_level: str, json_logs: bool) -> None:
    """Configure stdlib logging and structlog for the process.

    Args:
        log_level: Root log level name (e.g. ``INFO``).
        json_logs: When True, emit JSON lines (preferred outside local/dev).
    """
    level = getattr(logging, log_level.upper(), logging.INFO)

    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.UnicodeDecoder(),
        redact_sensitive_fields,
    ]

    if json_logs:
        renderer: structlog.types.Processor = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=True)

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
        foreign_pre_chain=shared_processors,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)

    # Quiet noisy third-party loggers in production-like modes.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


_SENSITIVE_KEYS = frozenset(
    {
        "authorization",
        "password",
        "secret",
        "token",
        "access_token",
        "refresh_token",
        "jwt",
        "api_key",
        "client_secret",
        "webhook_secret",
        "signature",
        "x-nexus-signature",
        "database_url",
        "redis_url",
    }
)


def redact_sensitive_fields(
    logger: Any,
    method_name: str,
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    """Redact secrets and credentials from structured log events."""
    _ = logger, method_name
    for key in list(event_dict):
        lowered = key.lower()
        sensitive_name = lowered in _SENSITIVE_KEYS or any(
            fragment in lowered for fragment in ("secret", "password", "token", "authorization")
        )
        value = event_dict[key]
        sensitive_value = isinstance(value, str) and (
            "postgresql+" in value or value.startswith("Bearer ")
        )
        if sensitive_name or sensitive_value:
            event_dict[key] = "[REDACTED]"
    return event_dict


def get_logger(name: str | None = None) -> Any:
    """Return a structlog bound logger."""
    return structlog.get_logger(name)
