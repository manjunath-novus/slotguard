"""Shared metadata for Alembic and future models."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base for SlotGuard ORM models."""
