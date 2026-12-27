"""Count all seat states at one PostgreSQL statement snapshot."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.schemas.availability import Availability

# The partial unique index guarantees at most one joined claim per seat.
SUMMARY = text("""
    SELECT e.id AS event_id, e.starts_at, statement_timestamp() AS as_of,
           count(s.id) AS total,
           count(*) FILTER (WHERE s.is_enabled AND r.id IS NULL) AS available,
           count(*) FILTER (WHERE NOT s.is_enabled) AS disabled,
           count(*) FILTER (WHERE r.status = 'HELD') AS held,
           count(*) FILTER (WHERE r.status = 'CONFIRMED') AS confirmed,
           min(r.expires_at) FILTER (WHERE r.status = 'HELD') AS earliest_hold
    FROM events e
    LEFT JOIN seats s ON s.event_id = e.id
    LEFT JOIN reservations r
      ON r.seat_id = s.id AND r.status IN ('HELD', 'CONFIRMED')
    WHERE e.id = :event_id
    GROUP BY e.id
""")


async def snapshot(
    db: AsyncSession, event_id: UUID
) -> tuple[Availability, datetime, datetime | None] | None:
    result = await db.execute(SUMMARY, {"event_id": event_id})
    row = result.mappings().one_or_none()
    if row is None:
        return None
    fields = dict(row)
    start = fields.pop("starts_at")
    deadline = fields.pop("earliest_hold")
    return Availability.model_validate(fields), start, deadline
