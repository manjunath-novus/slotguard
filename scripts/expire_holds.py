"""Run the SlotGuard PostgreSQL expiration worker."""

import argparse
import asyncio
import logging

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from slotguard.core.config import Settings
from slotguard.core.logging import configure_logging
from slotguard.db.session import database_url
from slotguard.services.expiration import run_once


async def run_worker(
    settings: Settings,
    once: bool,
    batch_size: int,
    poll_seconds: float,
) -> None:
    """Drain due rows and optionally continue polling until shutdown."""
    engine = create_async_engine(
        database_url(settings),
        pool_size=1,
        max_overflow=0,
        pool_pre_ping=True,
        pool_timeout=3,
        connect_args={
            "timeout": 3,
            "server_settings": {
                "application_name": "slotguard-expiry",
                "lock_timeout": "5s",
                "statement_timeout": "15s",
            },
        },
        hide_parameters=True,
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    logger = logging.getLogger("slotguard.expiration")
    try:
        while True:
            report = await run_once(sessions, batch_size)
            if once or report.expired_reservations or report.deleted_idempotency_keys:
                logger.info(
                    "Expiry pass finished. Expired holds=%d, deleted retry records=%d",
                    report.expired_reservations,
                    report.deleted_idempotency_keys,
                )
            if once:
                return
            await asyncio.sleep(poll_seconds)
    finally:
        await engine.dispose()


def main() -> None:
    """Parse the command line and start the worker."""
    settings = Settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--once",
        action="store_true",
        help="drain available work and exit (useful for a scheduled job)",
    )
    parser.add_argument(
        "--batch-size", type=int, default=settings.expiration_batch_size
    )
    parser.add_argument(
        "--poll-seconds", type=float, default=settings.expiration_poll_seconds
    )
    args = parser.parse_args()
    if not 1 <= args.batch_size <= 1000:
        parser.error("--batch-size must be between 1 and 1000")
    if not 0 < args.poll_seconds <= 60:
        parser.error("--poll-seconds must be greater than 0 and at most 60")
    configure_logging(settings)
    asyncio.run(run_worker(settings, args.once, args.batch_size, args.poll_seconds))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit(130) from None
