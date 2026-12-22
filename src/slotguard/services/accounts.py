"""Create accounts using the database's default USER role."""

from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.core.errors import AppError
from slotguard.core.passwords import Passwords
from slotguard.repositories.accounts import insert_account
from slotguard.schemas.accounts import Account, Registration


async def register(
    db: AsyncSession, passwords: Passwords, data: Registration
) -> Account:
    # Do expensive password work before borrowing a database connection.
    encoded = await passwords.hash(data.password)
    async with db.begin():
        user = await insert_account(db, data.email, encoded)
        if user is None:
            raise AppError(409, "email_unavailable", "Email is unavailable.")
        return Account.model_validate(user)
