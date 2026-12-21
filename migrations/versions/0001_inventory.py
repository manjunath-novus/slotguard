"""Create accounts, concerts and assigned seats."""

import sqlalchemy as sa
from alembic import op

revision = "0001_inventory"
down_revision = None
branch_labels = None
depends_on = None


def uid() -> sa.Column[object]:
    return sa.Column(
        "id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")
    )


def upgrade() -> None:
    op.create_table(
        "users",
        uid(),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.String(16), server_default="USER", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "email = lower(email) AND email !~ '[[:space:]]' AND email <> ''",
            name="ck_users_email_canonical",
        ),
        sa.UniqueConstraint("email", name="uq_users_email"),
        sa.CheckConstraint("role IN ('USER', 'ADMIN')", name="ck_users_role"),
        sa.CheckConstraint("password_hash ~ '[^[:space:]]'", name="ck_users_hash"),
    )
    op.create_table(
        "events",
        uid(),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("venue", sa.String(160), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("title ~ '[^[:space:]]'", name="ck_events_title"),
        sa.CheckConstraint("venue ~ '[^[:space:]]'", name="ck_events_venue"),
    )
    op.create_index("ix_events_starts_at_id", "events", ["starts_at", "id"])
    op.create_table(
        "seats",
        uid(),
        sa.Column(
            "event_id",
            sa.Uuid(),
            sa.ForeignKey("events.id", name="fk_seats_event", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("label", sa.String(32), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("event_id", "label", name="uq_seats_event_label"),
        sa.CheckConstraint("label ~ '^[A-Z0-9]+(-[A-Z0-9]+)*$'", name="ck_seats_label"),
    )


def downgrade() -> None:
    op.drop_table("seats")
    op.drop_table("events")
    op.drop_table("users")
