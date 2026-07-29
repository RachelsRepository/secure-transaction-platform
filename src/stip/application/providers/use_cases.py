"""Use cases for outbound provider calls and inbound callbacks."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from stip.application.providers.callback_ports import ProviderCallbackRepository
from stip.application.providers.ports import PaymentProvider
from stip.domain.exceptions import NotFoundError, ValidationError
from stip.domain.providers.models import (
    ProcessedCallback,
    ProviderName,
    ProviderPaymentRequest,
    ProviderPaymentResult,
)


@dataclass(frozen=True, slots=True)
class CreateProviderPaymentCommand:
    provider: ProviderName
    amount_minor: int
    currency: str
    reference: str
    idempotency_key: str
    metadata: dict[str, str]


@dataclass(frozen=True, slots=True)
class ProcessProviderCallbackCommand:
    provider: ProviderName
    headers: dict[str, str]
    body: bytes


class ProviderResolver:
    """Content-based router / catalog: resolve a ``PaymentProvider`` by ``ProviderName``."""

    def __init__(self, providers: Mapping[ProviderName, PaymentProvider]) -> None:
        self._providers = dict(providers)

    def get(self, name: ProviderName) -> PaymentProvider:
        provider = self._providers.get(name)
        if provider is None:
            msg = f"unknown provider: {name}"
            raise NotFoundError(msg)
        return provider

    def names(self) -> list[ProviderName]:
        return sorted(self._providers.keys(), key=lambda item: item.value)


class CreateProviderPayment:
    def __init__(self, resolver: ProviderResolver) -> None:
        self._resolver = resolver

    async def execute(self, command: CreateProviderPaymentCommand) -> ProviderPaymentResult:
        provider = self._resolver.get(command.provider)
        request = ProviderPaymentRequest(
            amount_minor=command.amount_minor,
            currency=command.currency,
            reference=command.reference,
            idempotency_key=command.idempotency_key,
            metadata=command.metadata,
        )
        return await provider.create_payment(request)


class GetProviderPayment:
    def __init__(self, resolver: ProviderResolver) -> None:
        self._resolver = resolver

    async def execute(self, *, provider: ProviderName, external_id: str) -> ProviderPaymentResult:
        if not external_id.strip():
            msg = "external_id must not be empty"
            raise ValidationError(msg)
        return await self._resolver.get(provider).get_payment(external_id)


class ProcessProviderCallback:
    """Idempotent receiver for provider callbacks (duplicate-safe)."""

    def __init__(
        self,
        resolver: ProviderResolver,
        callbacks: ProviderCallbackRepository,
    ) -> None:
        self._resolver = resolver
        self._callbacks = callbacks

    async def execute(self, command: ProcessProviderCallbackCommand) -> ProcessedCallback:
        provider = self._resolver.get(command.provider)
        if not provider.verify_callback(headers=command.headers, body=command.body):
            msg = "invalid provider callback signature"
            raise ValidationError(msg)

        event = provider.parse_callback(headers=command.headers, body=command.body)
        existing = await self._callbacks.get_by_event_id(
            provider=command.provider,
            event_id=event.event_id,
        )
        if existing is not None:
            return ProcessedCallback.create(
                provider=command.provider,
                event=event,
                duplicate=True,
                processed_id=existing.id,
                now=existing.processed_at,
            )

        record = ProcessedCallback.create(
            provider=command.provider,
            event=event,
            duplicate=False,
        )
        return await self._callbacks.add(record)
