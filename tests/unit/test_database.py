"""Check credential handling without needing a database connection."""

from pydantic import SecretStr

from slotguard.core.config import Settings
from slotguard.db.session import database_url


def test_url_handles_reserved_characters() -> None:
    password = "a@b:/%# ?"
    settings = Settings(_env_file=None, db_password=SecretStr(password))
    url = database_url(settings)
    assert url.drivername == "postgresql+asyncpg"
    assert url.password == password
    assert password not in str(url)
    assert password not in repr(settings)
