"""Unit tests for idempotent provider callback processing."""

import json

import httpx
import pytest

from stip.application.providers.use_cases import (
    ProcessProviderCallback,
    ProcessProviderCallbackCommand,
    ProviderResolver,
)
from stip.domain.providers.models import ProcessedCallback, ProviderName
from stip.infrastructure.providers.http import sign_hmac_sha256
from stip.infrastructure.providers.nexuspay import NexusPayAdapter


class InMemoryCallbackRepository:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str], ProcessedCallback] = {}

    async def get_by_event_id(self, *, provider: ProviderName, event_id: str):
        return self._items.get((provider.value, event_id))

    async def add(self, record: ProcessedCallback) -> ProcessedCallback:
        self._items[(record.provider.value, record.event_id)] = record
        return record


@pytest.mark.asyncio
async def test_duplicate_callbacks_are_idempotent() -> None:
    async with httpx.AsyncClient(base_url="https://nexuspay.test") as client:
        adapter = NexusPayAdapter(client, api_key="k", webhook_secret="secret")
        resolver = ProviderResolver({ProviderName.NEXUSPAY: adapter})
        repo = InMemoryCallbackRepository()
        use_case = ProcessProviderCallback(resolver, repo)

        body = json.dumps(
            {
                "id": "evt_dup",
                "type": "charge.captured",
                "created_at": "2026-07-28T12:00:00+00:00",
                "data": {
                    "id": "ch_1",
                    "status": "captured",
                    "amount": 100,
                    "currency": "USD",
                },
            }
        ).encode()
        headers = {"X-Nexus-Signature": sign_hmac_sha256(secret="secret", body=body)}
        command = ProcessProviderCallbackCommand(
            provider=ProviderName.NEXUSPAY,
            headers=headers,
            body=body,
        )
        first = await use_case.execute(command)
        second = await use_case.execute(command)
        assert first.duplicate is False
        assert second.duplicate is True
        assert second.event_id == first.event_id
        assert second.id == first.id
        assert len(repo._items) == 1
