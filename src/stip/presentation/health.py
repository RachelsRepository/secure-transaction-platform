"""Health and readiness HTTP endpoints."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from stip.infrastructure.database import check_database_connection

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
async def liveness() -> LivenessResponse:
    return LivenessResponse(status="ok")


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Readiness probe",
    description=(
        "Returns 200 when PostgreSQL is reachable. Returns 503 when a required dependency is down."
    ),
    responses={
        503: {
            "model": ReadinessResponse,
            "description": "One or more dependencies are unavailable.",
        },
    },
)
async def readiness(
    engine: Annotated[Any, Depends(get_engine)],
) -> JSONResponse:
    database = await check_database_connection(engine)
    checks = {"database": ComponentStatus.model_validate(database)}
    all_up = all(component.status == "up" for component in checks.values())
    payload = ReadinessResponse(
        status="ok" if all_up else "degraded",
        checks=checks,
    )
    http_status = status.HTTP_200_OK if all_up else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=http_status, content=payload.model_dump())
