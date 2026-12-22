"""Create a new development admin. Existing accounts are never promoted."""

import asyncio
import sys
from getpass import getpass

from pydantic import ValidationError

from slotguard.core.config import Settings
from slotguard.core.passwords import Passwords
from slotguard.db.session import open_resources
from slotguard.repositories.accounts import insert_account
from slotguard.schemas.accounts import Registration


async def main() -> None:
    settings = Settings()
    if settings.environment != "development" or settings.db_host != "127.0.0.1":
        raise SystemExit("This command is restricted to local development.")
    if not sys.stdin.isatty():
        raise SystemExit("Use an interactive terminal.")
    email = input("New local admin email: ")
    password = getpass("New password (15 to 128 characters): ")
    if getpass("Confirm password: ") != password:
        raise SystemExit("Passwords did not match.")
    try:
        data = Registration.model_validate({"email": email, "password": password})
    except ValidationError:
        raise SystemExit("Check the email and password rules.") from None
    encoded = await Passwords().hash(data.password)
    async with open_resources(settings) as resources, resources.sessions.begin() as db:
        user = await insert_account(db, data.email, encoded)
        if user is None:
            raise SystemExit("Email already registered. Existing account unchanged.")
        user.role = "ADMIN"
    print("Created local admin.")


if __name__ == "__main__":
    asyncio.run(main())
