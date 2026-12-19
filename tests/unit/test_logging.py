"""Unit tests for structured application logging."""

import json
import logging
import sys
from datetime import datetime

from slotguard.core.logging import JsonFormatter


def test_json_formatter_output() -> None:
    """Verify the structured log format."""

    formatter = JsonFormatter()

    record = logging.LogRecord(
        name="slotguard.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="Application started",
        args=(),
        exc_info=None,
        func="test_function",
    )

    result = json.loads(formatter.format(record))

    assert result["level"] == "INFO"
    assert result["logger"] == "slotguard.test"
    assert result["message"] == "Application started"
    assert result["function"] == "test_function"

    timestamp = datetime.fromisoformat(result["timestamp"])

    assert timestamp.tzinfo is not None
    assert "exception" not in result


def test_json_formatter_message_interpolation() -> None:
    """Verify parameterized log messages are formatted correctly."""

    formatter = JsonFormatter()

    record = logging.LogRecord(
        name="slotguard.test",
        level=logging.WARNING,
        pathname=__file__,
        lineno=20,
        msg="Seat %s is unavailable",
        args=("A-10",),
        exc_info=None,
    )

    result = json.loads(formatter.format(record))

    assert result["level"] == "WARNING"
    assert result["message"] == "Seat A-10 is unavailable"


def test_json_formatter_includes_exception() -> None:
    """Verify exception details are serialized into JSON logs."""

    formatter = JsonFormatter()

    try:
        raise ValueError("Invalid reservation state")
    except ValueError:
        record = logging.LogRecord(
            name="slotguard.test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=30,
            msg="Reservation operation failed",
            args=(),
            exc_info=sys.exc_info(),
        )

    result = json.loads(formatter.format(record))

    assert result["level"] == "ERROR"
    assert result["message"] == "Reservation operation failed"
    assert "exception" in result
    assert "ValueError" in result["exception"]
    assert "Invalid reservation state" in result["exception"]
