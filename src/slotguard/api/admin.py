"""All operations under this router require the current ADMIN role."""

from fastapi import APIRouter, Depends, Response

from slotguard.api.dependencies import Database, require_admin
from slotguard.core.errors import Problem
from slotguard.schemas.accounts import InventorySummary
from slotguard.services.inventory import summary

router = APIRouter(
    prefix="/admin",
    tags=["Administration"],
    dependencies=[Depends(require_admin)],
    responses={401: {"model": Problem}, 403: {"model": Problem}},
)


@router.get("/inventory/summary")
async def inventory_summary(db: Database, response: Response) -> InventorySummary:
    response.headers["Cache-Control"] = "no-store"
    return await summary(db)
