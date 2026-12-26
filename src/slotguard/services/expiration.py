"""Bounded PostgreSQL cleanup for expired holds and idempotency responses."""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from slotguard.repositories.expiration import (
    delete_expired_idempotency_batch,
    expire_due_batch,
)


@dataclass(frozen=True, slots=True)
class CleanupReport:
    """Rows committed by one worker pass."""

    expired_reservations: int
    deleted_idempotency_keys: int


async def run_once(
    sessions: async_sessionmaker[AsyncSession], batch_size: int
) -> CleanupReport:
    """Drain available work in bounded transactions until neither scan fills a batch."""
    if not 1 <= batch_size <= 1000:
        raise ValueError("batch_size must be between 1 and 1000")
    total_expired = 0
    total_deleted = 0
    while True:
        async with sessions.begin() as db:
            expired = await expire_due_batch(db, batch_size)
            deleted = await delete_expired_idempotency_batch(db, batch_size)
        total_expired += expired
        total_deleted += deleted
        if expired < batch_size and deleted < batch_size:
            return CleanupReport(total_expired, total_deleted)
