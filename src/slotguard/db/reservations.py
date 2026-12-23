"""Store hold history. PostgreSQL arbitrates competing active claims."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Computed,
    DateTime,
    FetchedValue,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from slotguard.db.base import Base


class Reservation(Base):
    __tablename__ = "reservations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["seat_id", "requires_enabled"],
            ["seats.id", "seats.is_enabled"],
            name="fk_reservations_seat_enabled",
        ),
        CheckConstraint(
            "status IN ('HELD', 'CONFIRMED', 'CANCELLED', 'EXPIRED')",
            name="ck_reservations_status",
        ),
        CheckConstraint("expires_at > held_at", name="ck_reservations_deadline"),
        CheckConstraint(
            "(status = 'HELD') = (resolved_at IS NULL)",
            name="ck_reservations_resolution",
        ),
        Index(
            "uq_reservations_active_seat",
            "seat_id",
            unique=True,
            postgresql_where=text("status IN ('HELD', 'CONFIRMED')"),
        ),
        Index(
            "ix_reservations_due",
            "expires_at",
            "id",
            postgresql_where=text("status = 'HELD'"),
        ),
        Index("ix_reservations_user", "user_id", "held_at"),
        Index("ix_reservations_seat_history", "seat_id", "held_at"),
    )

    id: Mapped[UUID] = mapped_column(
        primary_key=True, server_default=func.gen_random_uuid()
    )
    seat_id: Mapped[UUID] = mapped_column(
        ForeignKey("seats.id", name="fk_reservations_seat", ondelete="RESTRICT")
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", name="fk_reservations_user", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(16), server_default="HELD")
    held_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_onupdate=FetchedValue()
    )
    requires_enabled: Mapped[bool | None] = mapped_column(
        Computed(
            "CASE WHEN status IN ('HELD', 'CONFIRMED') THEN true END", persisted=True
        )
    )
