"""Read administrative inventory counts in a single statement."""

from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.repositories.inventory import seat_counts
from slotguard.schemas.accounts import InventorySummary


async def summary(db: AsyncSession) -> InventorySummary:
    async with db.begin():
        total, enabled = await seat_counts(db)
        return InventorySummary(total_seats=total, enabled_seats=enabled)
