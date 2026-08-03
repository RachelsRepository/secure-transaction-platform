"""Health and readiness HTTP endpoints."""

from __future__ import annotations

import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from stip.infrastructure.health_checks import check_all_dependencies
from stip.presentation.metrics import DEPENDENCY_LATENCY, DEPENDENCY_STATUS

router = APIRouter(tags=["Health"])


class ComponentStatus(BaseModel):
    """Status of a single dependency."""

    status: str = Field(description="Component status: up or down.")
    error: str | None = Field(default=None, description="Error type when status is down.")


class LivenessResponse(BaseModel):
    """Process liveness response."""

    status: str = Field(description="Always 'ok' when the process can serve this endpoint.")


class ReadinessResponse(BaseModel):
    """Aggregate readiness of required dependencies."""

    status: str = Field(description="'ok' when all required components are up, else 'degraded'.")
    checks: dict[str, ComponentStatus]


def get_engine(request: Request) -> Any:
    """Resolve the async SQLAlchemy engine from application state."""
    return request.app.state.engine


@router.get(
    "/health",
    response_model=LivenessResponse,
    summary="Liveness probe",
    description="Returns 200 when the API process is running. Does not check dependencies.",
)
@router.get(
    "/health/live",
    response_model=LivenessResponse,
    summary="Liveness probe (alias)",
    include_in_schema=False,
)
async def liveness() -> LivenessResponse:
    return LivenessResponse(status="ok")


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Readiness probe",
    description=(
        "Returns 200 when PostgreSQL, Redis, and Kafka/Redpanda are reachable. "
        "Returns 503 when a required dependency is down."
    ),
    responses={
        503: {
            "model": ReadinessResponse,
            "description": "One or more dependencies are unavailable.",
        },
    },
)
@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    summary="Readiness probe (alias)",
    include_in_schema=False,
)
async def readiness(
    request: Request,
    engine: Annotated[Any, Depends(get_engine)],
) -> JSONResponse:
    settings = request.app.state.settings
    redis = getattr(request.app.state, "redis", None)
    started = time.perf_counter()
    raw = await check_all_dependencies(
        engine=engine,
        redis=redis,
        kafka_bootstrap_servers=settings.kafka_bootstrap_servers,
    )
    elapsed = time.perf_counter() - started
    checks: dict[str, ComponentStatus] = {}
    for name, payload in raw.items():
        DEPENDENCY_STATUS.labels(dependency=name, status=payload.get("status", "down")).inc()
        DEPENDENCY_LATENCY.labels(dependency=name).observe(elapsed)
        checks[name] = ComponentStatus.model_validate(payload)

    all_up = all(component.status == "up" for component in checks.values())
    body = ReadinessResponse(
        status="ok" if all_up else "degraded",
        checks=checks,
    )
    http_status = status.HTTP_200_OK if all_up else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=http_status, content=body.model_dump())
