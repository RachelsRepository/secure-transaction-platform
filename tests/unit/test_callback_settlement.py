"""Callback settlement against payment intents."""

import json
from uuid import uuid4

import httpx
import pytest

from stip.application.ledger.holds import CaptureHold, HoldCommand, PlaceHold
from stip.application.providers.use_cases import (
    ProcessProviderCallback,
    ProcessProviderCallbackCommand,
    ProviderResolver,
)
from stip.domain.ledger.posting import LedgerPoster
from stip.domain.payments.intent import PaymentIntent, PaymentIntentStatus
from stip.domain.providers.models import ProcessedCallback, ProviderName
from stip.domain.wallets.wallet import Wallet
from stip.infrastructure.providers.http import sign_hmac_sha256
from stip.infrastructure.providers.nexuspay import NexusPayAdapter
from tests.fakes import InMemoryAuditRepository, InMemoryOutboxRepository, ledger_stack
from tests.unit.test_holds_use_cases import FakeJournals, InMemoryHoldRepository


class InMemoryCallbackRepository:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str], ProcessedCallback] = {}

    async def get_by_event_id(self, *, provider: ProviderName, event_id: str):
        return self._items.get((provider.value, event_id))

    async def add(self, record: ProcessedCallback) -> ProcessedCallback:
        self._items[(record.provider.value, record.event_id)] = record
        return record


class InMemoryIntents:
    def __init__(self) -> None:
        self._by_ext: dict[tuple[str, str], PaymentIntent] = {}
        self._by_id: dict = {}

    async def add(self, intent: PaymentIntent) -> PaymentIntent:
        self._by_id[intent.id] = intent
        if intent.external_payment_id:
            self._by_ext[(intent.provider.value, intent.external_payment_id)] = intent
        return intent

    async def get_by_external_id_for_update(
        self,
        *,
        provider: ProviderName,
        external_payment_id: str,
    ):
        return self._by_ext.get((provider.value, external_payment_id))

    async def save(self, intent: PaymentIntent) -> PaymentIntent:
        self._by_id[intent.id] = intent
        if intent.external_payment_id:
            self._by_ext[(intent.provider.value, intent.external_payment_id)] = intent
        return intent


@pytest.mark.asyncio
async def test_settlement_callback_captures_hold() -> None:
    wallets, ledger, idempotency, audits, outbox = ledger_stack()
    holds = InMemoryHoldRepository()
    journals = FakeJournals()
    intents = InMemoryIntents()
    actor = uuid4()
    wallet = await wallets.add(
        LedgerPoster()
        .credit(Wallet.create(owner_id=uuid4(), currency="USD"), amount_minor=5000, actor_id=actor)
        .wallet
    )
    place = PlaceHold(
        wallets=wallets,
        holds=holds,  # type: ignore[arg-type]
        idempotency=idempotency,
        audits=audits,
        outbox=outbox,
        journals=journals,  # type: ignore[arg-type]
    )
    hold = await place.execute(
        HoldCommand(
            wallet_id=wallet.id,
            actor_id=actor,
            amount_minor=1000,
            idempotency_key="settle-hold",
        )
    )
    intent = (
        PaymentIntent.create(
            wallet_id=wallet.id,
            provider=ProviderName.NEXUSPAY,
            amount_minor=1000,
            currency="USD",
            actor_id=actor,
            reference="pay-1",
        )
        .transition(PaymentIntentStatus.HELD, hold_id=hold.id)
        .transition(
            PaymentIntentStatus.PENDING,
            external_payment_id="ch_settle_1",
        )
    )
    await intents.add(intent)

    async with httpx.AsyncClient(base_url="https://nexuspay.test") as client:
        adapter = NexusPayAdapter(client, api_key="k", webhook_secret="secret")
        resolver = ProviderResolver({ProviderName.NEXUSPAY: adapter})
        use_case = ProcessProviderCallback(
            resolver,
            InMemoryCallbackRepository(),
            intents=intents,  # type: ignore[arg-type]
            wallets=wallets,
            hold_repo=holds,  # type: ignore[arg-type]
            capture=CaptureHold(
                wallets=wallets,
                holds=holds,  # type: ignore[arg-type]
                idempotency=idempotency,
                audits=audits,
                outbox=outbox,
                journals=journals,  # type: ignore[arg-type]
            ),
            ledger=ledger,
            journals=journals,  # type: ignore[arg-type]
            audits=InMemoryAuditRepository(),
            outbox=InMemoryOutboxRepository(),
        )
        body = json.dumps(
            {
                "id": "evt_settle_1",
                "type": "charge.captured",
                "created_at": "2026-07-28T12:00:00+00:00",
                "data": {
                    "id": "ch_settle_1",
                    "status": "captured",
                    "amount": 1000,
                    "currency": "USD",
                },
            }
        ).encode()
        headers = {"X-Nexus-Signature": sign_hmac_sha256(secret="secret", body=body)}
        first = await use_case.execute(
            ProcessProviderCallbackCommand(
                provider=ProviderName.NEXUSPAY,
                headers=headers,
                body=body,
            )
        )
        assert first.duplicate is False
        saved = await intents.get_by_external_id_for_update(
            provider=ProviderName.NEXUSPAY,
            external_payment_id="ch_settle_1",
        )
        assert saved is not None
        assert saved.status == PaymentIntentStatus.SETTLED
        second = await use_case.execute(
            ProcessProviderCallbackCommand(
                provider=ProviderName.NEXUSPAY,
                headers=headers,
                body=body,
            )
        )
        assert second.duplicate is True
