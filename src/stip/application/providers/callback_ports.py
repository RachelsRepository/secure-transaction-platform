"""Ports for provider callback idempotency storage."""

from __future__ import annotations

from typing import Protocol

from stip.domain.providers.models import ProcessedCallback, ProviderName


class ProviderCallbackRepository(Protocol):
    """Stores processed callback event ids for idempotent receiver semantics."""

    async def get_by_event_id(
        self,
        *,
        provider: ProviderName,
        event_id: str,
    ) -> ProcessedCallback | None: ...

    async def add(self, record: ProcessedCallback) -> ProcessedCallback: ...
