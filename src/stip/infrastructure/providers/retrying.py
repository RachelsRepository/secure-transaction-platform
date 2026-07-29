"""Retrying gateway decorator around a PaymentProvider."""

from __future__ import annotations

from stip.application.providers.ports import PaymentProvider
from stip.application.providers.retry import RetryPolicy, with_retries
from stip.domain.providers.models import (
    ProviderCallbackEvent,
    ProviderName,
    ProviderPaymentRequest,
    ProviderPaymentResult,
)


class RetryingPaymentProvider:
    """Gateway that applies retry policy to outbound provider operations only.

    Callback verification/parsing remain synchronous and are not retried.
    """

    def __init__(self, inner: PaymentProvider, policy: RetryPolicy) -> None:
        self._inner = inner
        self._policy = policy

    @property
    def name(self) -> ProviderName:
        return self._inner.name

    async def create_payment(self, request: ProviderPaymentRequest) -> ProviderPaymentResult:
        return await with_retries(
            lambda: self._inner.create_payment(request),
            policy=self._policy,
            operation_name="create_payment",
            provider=self.name.value,
        )

    async def get_payment(self, external_id: str) -> ProviderPaymentResult:
        return await with_retries(
            lambda: self._inner.get_payment(external_id),
            policy=self._policy,
            operation_name="get_payment",
            provider=self.name.value,
        )

    async def refund_payment(
        self,
        *,
        external_id: str,
        amount_minor: int,
        idempotency_key: str,
    ) -> ProviderPaymentResult:
        return await with_retries(
            lambda: self._inner.refund_payment(
                external_id=external_id,
                amount_minor=amount_minor,
                idempotency_key=idempotency_key,
            ),
            policy=self._policy,
            operation_name="refund_payment",
            provider=self.name.value,
        )

    def verify_callback(self, *, headers: dict[str, str], body: bytes) -> bool:
        return self._inner.verify_callback(headers=headers, body=body)

    def parse_callback(self, *, headers: dict[str, str], body: bytes) -> ProviderCallbackEvent:
        return self._inner.parse_callback(headers=headers, body=body)
