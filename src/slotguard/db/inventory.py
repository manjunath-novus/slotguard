"""Accounts and individually addressable concert seats."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from slotguard.db.base import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "email = lower(email) AND email !~ '[[:space:]]' AND email <> ''",
            name="ck_users_email_canonical",
        ),
        UniqueConstraint("email", name="uq_users_email"),
        CheckConstraint("role IN ('USER', 'ADMIN')", name="ck_users_role"),
        CheckConstraint("password_hash ~ '[^[:space:]]'", name="ck_users_hash"),
    )

    id: Mapped[UUID] = mapped_column(
        primary_key=True, server_default=func.gen_random_uuid()
    )
    email: Mapped[str] = mapped_column(String(254))
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(16), server_default="USER")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint("title ~ '[^[:space:]]'", name="ck_events_title"),
        CheckConstraint("venue ~ '[^[:space:]]'", name="ck_events_venue"),
        Index("ix_events_starts_at_id", "starts_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(
        primary_key=True, server_default=func.gen_random_uuid()
    )
    title: Mapped[str] = mapped_column(String(160))
    venue: Mapped[str] = mapped_column(String(160))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Seat(Base):
    __tablename__ = "seats"
    __table_args__ = (
        UniqueConstraint("event_id", "label", name="uq_seats_event_label"),
        UniqueConstraint("id", "is_enabled", name="uq_seats_id_enabled"),
        CheckConstraint("version > 0", name="ck_seats_version"),
        CheckConstraint("label ~ '^[A-Z0-9]+(-[A-Z0-9]+)*$'", name="ck_seats_label"),
    )

    id: Mapped[UUID] = mapped_column(
        primary_key=True, server_default=func.gen_random_uuid()
    )
    event_id: Mapped[UUID] = mapped_column(
        ForeignKey("events.id", ondelete="RESTRICT", name="fk_seats_event")
    )
    label: Mapped[str] = mapped_column(String(32))
    is_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    version: Mapped[int] = mapped_column(server_default=text("1"))
