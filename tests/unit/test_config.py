"""Unit tests for application configuration."""

import pytest
from pydantic import ValidationError

from slotguard.core.config import Settings, get_settings


def test_default_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify application defaults without environment overrides."""

    for name in (
        "SLOTGUARD_APP_NAME",
        "SLOTGUARD_ENVIRONMENT",
        "SLOTGUARD_DEBUG",
        "SLOTGUARD_LOG_LEVEL",
        "SLOTGUARD_API_V1_PREFIX",
    ):
        monkeypatch.delenv(name, raising=False)

    settings = Settings(_env_file=None)

    assert settings.app_name == "SlotGuard"
    assert settings.environment == "development"
    assert settings.debug is False
    assert settings.log_level == "INFO"
    assert settings.api_v1_prefix == "/api/v1"
    assert settings.db_connect_timeout_seconds == 10


def test_environment_variable_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify environment variables override default settings."""

    monkeypatch.setenv("SLOTGUARD_LOG_LEVEL", "DEBUG")

    settings = Settings(_env_file=None)

    assert settings.log_level == "DEBUG"


def test_database_connect_timeout_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SLOTGUARD_DB_CONNECT_TIMEOUT_SECONDS", "12")
    settings = Settings(_env_file=None)
    assert settings.db_connect_timeout_seconds == 12


def test_invalid_environment_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject unknown application environments."""

    monkeypatch.setenv(
        "SLOTGUARD_ENVIRONMENT",
        "invalid-environment",
    )

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_invalid_log_level_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject unsupported logging levels."""

    monkeypatch.setenv("SLOTGUARD_LOG_LEVEL", "INVALID")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_invalid_api_prefix_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject API prefixes without a leading slash."""

    monkeypatch.setenv("SLOTGUARD_API_V1_PREFIX", "api/v1")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_are_cached() -> None:
    """Verify repeated calls return the cached settings instance."""

    get_settings.cache_clear()

    try:
        first = get_settings()
        second = get_settings()

        assert first is second
    finally:
        get_settings.cache_clear()
