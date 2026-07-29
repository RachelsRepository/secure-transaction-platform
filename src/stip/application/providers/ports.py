"""Application ports for payment providers."""

from __future__ import annotations

from typing import Protocol

from stip.domain.providers.models import (
    ProviderCallbackEvent,
    ProviderName,
    ProviderPaymentRequest,
    ProviderPaymentResult,
)


class PaymentProvider(Protocol):
    """Outbound/inbound port for a fictional payment provider adapter."""

    @property
    def name(self) -> ProviderName:
        """Stable provider identifier."""

    async def create_payment(self, request: ProviderPaymentRequest) -> ProviderPaymentResult:
        """Create/authorize a payment at the provider."""

    async def get_payment(self, external_id: str) -> ProviderPaymentResult:
        """Fetch payment status by provider-side id."""

    async def refund_payment(
        self,
        *,
        external_id: str,
        amount_minor: int,
        idempotency_key: str,
    ) -> ProviderPaymentResult:
        """Refund an existing provider payment (full or partial)."""

    def verify_callback(self, *, headers: dict[str, str], body: bytes) -> bool:
        """Verify callback authenticity (HMAC or equivalent)."""

    def parse_callback(self, *, headers: dict[str, str], body: bytes) -> ProviderCallbackEvent:
        """Translate provider payload into the canonical callback event."""
