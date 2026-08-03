"""OpenTelemetry tracing setup."""

from __future__ import annotations

from fastapi import FastAPI

from stip.infrastructure.config import Settings
from stip.infrastructure.logging import get_logger

logger = get_logger(__name__)


def setup_telemetry(app: FastAPI, settings: Settings) -> None:
    """Instrument FastAPI when ``STIP_OTEL_ENABLED=true``."""
    if not settings.otel_enabled:
        return
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
    except ImportError:
        logger.warning("otel_enabled but OpenTelemetry packages are unavailable")
        return

    resource = Resource.create({"service.name": settings.otel_service_name})
    provider = TracerProvider(resource=resource)
    if settings.otel_exporter_endpoint:
        exporter: OTLPSpanExporter | ConsoleSpanExporter = OTLPSpanExporter(
            endpoint=settings.otel_exporter_endpoint
        )
    else:
        exporter = ConsoleSpanExporter()
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(app)
    logger.info("otel_instrumentation_enabled", service=settings.otel_service_name)
