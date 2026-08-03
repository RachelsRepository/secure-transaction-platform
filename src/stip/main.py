"""FastAPI application factory and composition root."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from redis.asyncio import Redis

from stip import __version__
from stip.infrastructure.config import Settings, get_settings
from stip.infrastructure.database import create_engine, create_session_factory
from stip.infrastructure.logging import configure_logging, get_logger
from stip.infrastructure.providers.factory import build_provider_container
from stip.infrastructure.rate_limit import RedisFixedWindowLimiter
from stip.infrastructure.telemetry import setup_telemetry
from stip.presentation.admin import router as admin_router
from stip.presentation.auth_routes import router as auth_router
from stip.presentation.health import router as health_router
from stip.presentation.holds import router as holds_router
from stip.presentation.metrics import router as metrics_router
from stip.presentation.middleware import ObservabilityMiddleware
from stip.presentation.payments import router as payments_router
from stip.presentation.providers import router as providers_router
from stip.presentation.rate_limit import RateLimitMiddleware
from stip.presentation.transactions import router as transactions_router
from stip.presentation.wallets import router as wallets_router

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage startup and shutdown of shared resources."""
    settings: Settings = app.state.settings
    engine = create_engine(
        settings.database_url_str,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
    )
    session_factory = create_session_factory(engine)
    app.state.engine = engine
    app.state.session_factory = session_factory

    redis = Redis.from_url(
        settings.redis_url_str,
        decode_responses=False,
        socket_connect_timeout=1.0,
        socket_timeout=1.0,
    )
    app.state.redis = redis
    app.state.rate_limiter = RedisFixedWindowLimiter(
        redis,
        fail_closed=settings.rate_limit_fail_closed,
    )
    logger.info(
        "application_started",
        environment=settings.environment,
        version=__version__,
        providers=[name.value for name in app.state.provider_resolver.names()],
        rate_limit_fail_closed=settings.rate_limit_fail_closed,
    )
    try:
        yield
    finally:
        container = getattr(app.state, "provider_container", None)
        if container is not None:
            await container.aclose()
        redis_client = getattr(app.state, "redis", None)
        if redis_client is not None:
            await redis_client.aclose()
        await engine.dispose()
        logger.info("application_stopped")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure the FastAPI application.

    Args:
        settings: Optional settings override (useful for tests).

    Returns:
        A fully wired FastAPI application instance.
    """
    resolved = settings or get_settings()
    configure_logging(
        log_level=resolved.log_level,
        json_logs=resolved.environment != "local",
    )

    app = FastAPI(
        title="Secure Transaction Integration Platform",
        description=(
            "Production-style backend demonstrating secure APIs, wallet ledger processing, "
            "provider integrations, event-driven architecture, reconciliation, and observability."
        ),
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )
    app.state.settings = resolved
    app.state.redis = None
    app.state.rate_limiter = None
    provider_container = build_provider_container(resolved)
    app.state.provider_container = provider_container
    app.state.provider_resolver = provider_container.resolver

    if resolved.environment == "production":
        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=resolved.trusted_hosts_list,
        )
    app.add_middleware(RateLimitMiddleware, settings=resolved)
    app.add_middleware(ObservabilityMiddleware)
    setup_telemetry(app, resolved)

    app.include_router(health_router)
    app.include_router(metrics_router)
    app.include_router(auth_router, prefix=resolved.api_prefix)
    app.include_router(admin_router, prefix=resolved.api_prefix)
    app.include_router(wallets_router, prefix=resolved.api_prefix)
    app.include_router(transactions_router, prefix=resolved.api_prefix)
    app.include_router(holds_router, prefix=resolved.api_prefix)
    app.include_router(payments_router, prefix=resolved.api_prefix)
    app.include_router(providers_router, prefix=resolved.api_prefix)

    return app


app = create_app()
