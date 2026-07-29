"""Shared retry / resilience primitives for application services."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from stip.domain.exceptions import TemporaryError

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Exponential backoff with optional full jitter."""

    max_attempts: int = 3
    base_delay_seconds: float = 0.05
    max_delay_seconds: float = 2.0
    jitter: bool = True

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            msg = "max_attempts must be >= 1"
            raise ValueError(msg)
        if self.base_delay_seconds < 0 or self.max_delay_seconds < 0:
            msg = "delay values must be >= 0"
            raise ValueError(msg)

    def delay_for_attempt(self, attempt: int) -> float:
        """Return sleep seconds before the next attempt (attempt is 1-based after failure)."""
        uncapped: float = self.base_delay_seconds * (2.0 ** (attempt - 1))
        exp: float = uncapped if uncapped < self.max_delay_seconds else self.max_delay_seconds
        if not self.jitter:
            return exp
        jitter_unit: float = random.random()  # noqa: S311 — jitter, not crypto
        return exp * jitter_unit


async def with_retries[T](
    operation: Callable[[], Awaitable[T]],
    *,
    policy: RetryPolicy,
    operation_name: str,
    provider: str,
    retry_on: type[BaseException] | tuple[type[BaseException], ...] = TemporaryError,
) -> T:
    """Execute ``operation``, retrying only exceptions matching ``retry_on``."""
    attempt = 1
    while True:
        try:
            return await operation()
        except retry_on as exc:
            if attempt >= policy.max_attempts:
                logger.warning(
                    "retries_exhausted provider=%s operation=%s attempts=%s error=%s",
                    provider,
                    operation_name,
                    attempt,
                    exc,
                )
                raise
            delay = policy.delay_for_attempt(attempt)
            logger.info(
                "retry_scheduled provider=%s operation=%s attempt=%s delay=%s error=%s",
                provider,
                operation_name,
                attempt,
                delay,
                exc,
            )
            await asyncio.sleep(delay)
            attempt += 1
