"""Unit tests for the FastAPI application factory."""

from importlib.metadata import version

import pytest
from fastapi import FastAPI

from slotguard.core.config import Settings, get_settings
from slotguard.main import create_app


def test_create_app_uses_environment_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the factory loads settings when none are supplied."""

    monkeypatch.setenv("SLOTGUARD_APP_NAME", "SlotGuard Test")
    monkeypatch.setenv("SLOTGUARD_ENVIRONMENT", "testing")
    monkeypatch.setenv("SLOTGUARD_DEBUG", "false")

    get_settings.cache_clear()

    try:
        app = create_app()

        assert isinstance(app, FastAPI)
        assert app.title == "SlotGuard Test"
        assert app.version == version("slotguard")
        assert app.debug is False
    finally:
        get_settings.cache_clear()


def test_create_app_returns_independent_instances() -> None:
    """Verify each factory invocation creates a separate application."""

    settings = Settings(
        _env_file=None,
        environment="testing",
    )

    first_app = create_app(settings)
    second_app = create_app(settings)

    assert first_app is not second_app
    assert first_app.title == second_app.title
    assert (
        first_app.state.http_metrics.registry
        is not second_app.state.http_metrics.registry
    )
