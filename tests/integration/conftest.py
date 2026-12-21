"""Run schema tests in a transaction on the migrated development database."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.core.config import Settings
from slotguard.db.session import open_resources


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    async with open_resources(Settings()) as resources, resources.sessions() as session:
        try:
            yield session
        finally:
            await session.rollback()
