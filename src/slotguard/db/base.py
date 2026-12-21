"""Shared metadata for Alembic and SlotGuard models."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base for SlotGuard ORM models."""
