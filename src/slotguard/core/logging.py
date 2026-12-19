"""Structured JSON logging for SlotGuard."""

import json
import logging
import sys
from datetime import UTC, datetime

from slotguard.core.config import Settings


class JsonFormatter(logging.Formatter):
    """Format application log records as JSON."""

    def format(self, record: logging.LogRecord) -> str:
        """Serialize a log record into a JSON object."""

        log_entry: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(
                record.created,
                tz=UTC,
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "module": record.module,
            "function": record.funcName,
        }

        if record.exc_info:
            log_entry["exception"] = self.formatException(
                record.exc_info,
            )

        return json.dumps(
            log_entry,
            ensure_ascii=False,
        )


def configure_logging(settings: Settings) -> None:
    """Configure the SlotGuard application logger."""

    logger = logging.getLogger("slotguard")

    logger.setLevel(settings.log_level)
    logger.propagate = False

    for existing_handler in logger.handlers[:]:
        logger.removeHandler(existing_handler)
        existing_handler.close()

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    logger.addHandler(handler)
