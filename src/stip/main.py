"""FastAPI application factory and composition root."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from stip import __version__
from stip.infrastructure.config import Settings, get_settings
from stip.infrastructure.database import create_engine, create_session_factory
from stip.infrastructure.logging import configure_logging, get_logger
from stip.presentation.health import router as health_router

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
    logger.info(
        "application_started",
        environment=settings.environment,
        version=__version__,
    )
    try:
        yield
    finally:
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
    app.include_router(health_router)

    return app


app = create_app()
