"""Application health monitoring endpoints."""

from typing import Literal

from fastapi import APIRouter, status
from pydantic import BaseModel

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
