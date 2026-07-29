"""Provider factory / registry wiring."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from stip.application.providers.retry import RetryPolicy
from stip.application.providers.use_cases import ProviderResolver
from stip.domain.providers.models import ProviderName
from stip.infrastructure.config import Settings
from stip.infrastructure.providers.ledgerlink import LedgerLinkAdapter
from stip.infrastructure.providers.nexuspay import NexusPayAdapter
from stip.infrastructure.providers.orbitclear import OrbitClearAdapter
from stip.infrastructure.providers.retrying import RetryingPaymentProvider


@dataclass(slots=True)
class ProviderContainer:
    """Holds provider resolver and HTTP clients for lifecycle management."""

    resolver: ProviderResolver
    clients: list[httpx.AsyncClient]

    async def aclose(self) -> None:
        for client in self.clients:
            await client.aclose()


def build_provider_container(settings: Settings) -> ProviderContainer:
    """Construct retry-wrapped adapters for all configured fictional providers."""
    timeout = httpx.Timeout(settings.provider_timeout_seconds)
    policy = RetryPolicy(
        max_attempts=settings.provider_max_attempts,
        base_delay_seconds=settings.provider_backoff_base_seconds,
        max_delay_seconds=settings.provider_backoff_max_seconds,
        jitter=True,
    )

    nexus_client = httpx.AsyncClient(base_url=settings.nexuspay_base_url, timeout=timeout)
    orbit_client = httpx.AsyncClient(base_url=settings.orbitclear_base_url, timeout=timeout)
    ledger_client = httpx.AsyncClient(base_url=settings.ledgerlink_base_url, timeout=timeout)

    providers = {
        ProviderName.NEXUSPAY: RetryingPaymentProvider(
            NexusPayAdapter(
                nexus_client,
                api_key=settings.nexuspay_api_key,
                webhook_secret=settings.nexuspay_webhook_secret,
            ),
            policy,
        ),
        ProviderName.ORBITCLEAR: RetryingPaymentProvider(
            OrbitClearAdapter(
                orbit_client,
                client_id=settings.orbitclear_client_id,
                client_secret=settings.orbitclear_client_secret,
                webhook_secret=settings.orbitclear_webhook_secret,
            ),
            policy,
        ),
        ProviderName.LEDGERLINK: RetryingPaymentProvider(
            LedgerLinkAdapter(
                ledger_client,
                account_code=settings.ledgerlink_account_code,
                api_token=settings.ledgerlink_api_token,
                webhook_secret=settings.ledgerlink_webhook_secret,
            ),
            policy,
        ),
    }
    return ProviderContainer(
        resolver=ProviderResolver(providers),
        clients=[nexus_client, orbit_client, ledger_client],
    )
