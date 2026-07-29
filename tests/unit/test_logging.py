"""Unit tests for structured logging setup."""

import logging

from stip.infrastructure.logging import configure_logging, get_logger


def test_configure_logging_json_mode() -> None:
    configure_logging(log_level="INFO", json_logs=True)
    logger = get_logger("stip.test")
    logger.info("logging_configured", mode="json")
    assert logging.getLogger().level == logging.INFO


def test_configure_logging_console_mode() -> None:
    configure_logging(log_level="WARNING", json_logs=False)
    assert logging.getLogger().level == logging.WARNING
