"""Inventory read queries."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.db.inventory import Seat


async def seat_counts(db: AsyncSession) -> tuple[int, int]:
    result = await db.execute(
        select(func.count(Seat.id), func.count(Seat.id).filter(Seat.is_enabled))
    )
    total, enabled = result.one()
    return total, enabled
