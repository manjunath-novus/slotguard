"""Claim only unlocked work eligible at the start of each SQL statement."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def expire_due_batch(db: AsyncSession, batch_size: int) -> int:
    """Mark one batch of due holds EXPIRED without waiting on other workers."""
    statement = text(
        """
        WITH due AS (
            SELECT id
            FROM reservations
            WHERE status = 'HELD' AND expires_at <= statement_timestamp()
            ORDER BY expires_at, id
            LIMIT :batch_size
            FOR UPDATE SKIP LOCKED
        )
        UPDATE reservations AS reservation
        SET status = 'EXPIRED'
        FROM due
        WHERE reservation.id = due.id
        RETURNING 1
        """
    )
    result = await db.execute(statement, {"batch_size": batch_size})
    return len(result.all())


async def delete_expired_idempotency_batch(db: AsyncSession, batch_size: int) -> int:
    """Delete expired response records in a bounded, concurrency-safe batch."""
    statement = text(
        """
        WITH expired AS (
            SELECT user_id, operation, key
            FROM idempotency_keys
            WHERE expires_at <= statement_timestamp()
            ORDER BY expires_at, user_id, operation, key
            LIMIT :batch_size
            FOR UPDATE SKIP LOCKED
        )
        DELETE FROM idempotency_keys AS key_record
        USING expired
        WHERE (key_record.user_id, key_record.operation, key_record.key)
            = (expired.user_id, expired.operation, expired.key)
        RETURNING 1
        """
    )
    result = await db.execute(statement, {"batch_size": batch_size})
    return len(result.all())
