"""Application health monitoring endpoints."""

from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel

from slotguard.core.readiness import check_dependencies

router = APIRouter(
    prefix="/health",
    tags=["Health"],
)


class LivenessResponse(BaseModel):
    """Response indicating that the application is running."""

    status: Literal["ok"] = "ok"


@router.get(
    "/live",
    response_model=LivenessResponse,
    status_code=status.HTTP_200_OK,
    summary="Check application liveness",
    description="Verify that the application process is responsive.",
)
async def liveness() -> LivenessResponse:
    """Return the application liveness status."""

    return LivenessResponse()


class ReadinessResponse(BaseModel):
    status: Literal["ready", "degraded", "unavailable"]
    database: Literal["connected", "unavailable"]
    redis: Literal["connected", "unavailable"]


@router.get(
    "/ready",
    responses={
        503: {"model": ReadinessResponse, "description": "PostgreSQL unavailable"}
    },
)
async def readiness(request: Request, response: Response) -> ReadinessResponse:
    """PostgreSQL is required. Redis is optional."""
    database, cache = await check_dependencies(request.app.state.resources)
    if not database:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    response.headers["Cache-Control"] = "no-store"
    return ReadinessResponse(
        status="unavailable" if not database else "ready" if cache else "degraded",
        database="connected" if database else "unavailable",
        redis="connected" if cache else "unavailable",
    )
