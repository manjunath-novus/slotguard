"""Run schema tests in a transaction on the migrated development database."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.core.config import Settings
from slotguard.db.session import open_resources

from .auth_helpers import auth_case as auth_case
from .catalog_helpers import catalog as catalog
from .catalog_helpers import held as held
from .catalog_helpers import target as target


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    async with open_resources(Settings()) as resources, resources.sessions() as session:
        try:
            yield session
        finally:
            await session.rollback()
