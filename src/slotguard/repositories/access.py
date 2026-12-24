"""Read current roles and evaluate expiry on the database clock."""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.db.access import AccessSession
from slotguard.db.inventory import User


async def issue(db: AsyncSession, user: User, digest: bytes, ttl: int) -> bool:
    # Password verification happens outside a transaction. Recheck the same
    # credentials under a shared row lock so a concurrent change cannot slip in.
    current_id = await db.scalar(
        select(User.id)
        .where(
            User.id == user.id,
            User.password_hash == user.password_hash,
            User.email == user.email,
        )
        .with_for_update(read=True)
    )
    if current_id is None:
        return False
    await db.execute(
        insert(AccessSession).values(
            user_id=current_id,
            token_digest=digest,
            expires_at=func.now() + timedelta(seconds=ttl),
        )
    )
    return True


async def owner(db: AsyncSession, digest: bytes) -> User | None:
    statement = (
        select(User)
        .join(AccessSession)
        .where(
            AccessSession.token_digest == digest,
            AccessSession.expires_at > func.clock_timestamp(),
        )
    )
    return await db.scalar(statement)


async def revoke(db: AsyncSession, digest: bytes) -> bool:
    statement = (
        delete(AccessSession)
        .where(
            AccessSession.token_digest == digest,
            AccessSession.expires_at > func.clock_timestamp(),
        )
        .returning(AccessSession.user_id)
    )
    return await db.scalar(statement) is not None


async def lock_role(db: AsyncSession, digest: bytes) -> str | None:
    """Hold shared locks on the user and session through an admin write."""
    statement = (
        select(User.role)
        .join(AccessSession)
        .where(
            AccessSession.token_digest == digest,
            AccessSession.expires_at > func.clock_timestamp(),
        )
        .with_for_update(read=True)
    )
    return await db.scalar(statement)


async def lock_session(db: AsyncSession, digest: bytes) -> tuple[UUID, datetime] | None:
    """Prevent a concurrent logout from committing during a reservation write."""
    row = (
        await db.execute(
            select(AccessSession.user_id, AccessSession.expires_at)
            .where(
                AccessSession.token_digest == digest,
                AccessSession.expires_at > func.clock_timestamp(),
            )
            .with_for_update(read=True)
        )
    ).one_or_none()
    return None if row is None else (row.user_id, row.expires_at)
