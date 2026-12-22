"""Account statements. Callers own the transaction."""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.db.inventory import User


async def insert_account(
    db: AsyncSession, email: str, password_hash: str
) -> User | None:
    statement = (
        insert(User)
        .values(email=email, password_hash=password_hash)
        .on_conflict_do_nothing(constraint="uq_users_email")
        .returning(User)
    )
    return await db.scalar(statement)


async def by_email(db: AsyncSession, email: str) -> User | None:
    return await db.scalar(select(User).where(User.email == email))
