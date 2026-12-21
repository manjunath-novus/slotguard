"""Preserve seat history while enforcing at most one active claim."""

import sqlalchemy as sa
from alembic import op

revision = "0002_reservations"
down_revision = "0001_inventory"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "reservations",
        sa.Column(
            "id",
            sa.Uuid(),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "seat_id",
            sa.Uuid(),
            sa.ForeignKey("seats.id", name="fk_reservations_seat", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", name="fk_reservations_user", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("status", sa.String(16), nullable=False, server_default="HELD"),
        sa.Column(
            "held_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('HELD', 'CONFIRMED', 'CANCELLED', 'EXPIRED')",
            name="ck_reservations_status",
        ),
        sa.CheckConstraint("expires_at > held_at", name="ck_reservations_deadline"),
        sa.CheckConstraint(
            "(status = 'HELD') = (resolved_at IS NULL)",
            name="ck_reservations_resolution",
        ),
    )
    op.create_index(
        "uq_reservations_active_seat",
        "reservations",
        ["seat_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('HELD', 'CONFIRMED')"),
    )
    op.create_index(
        "ix_reservations_due",
        "reservations",
        ["expires_at", "id"],
        postgresql_where=sa.text("status = 'HELD'"),
    )
    op.create_index("ix_reservations_user", "reservations", ["user_id", "held_at"])
    op.create_index(
        "ix_reservations_seat_history", "reservations", ["seat_id", "held_at"]
    )

    # CHECK constraints see one row image. This guard also compares OLD and NEW.
    op.execute("""
        CREATE FUNCTION guard_reservation_transition() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.status <> 'HELD' OR NEW.held_at > clock_timestamp() THEN
                    RAISE EXCEPTION 'invalid initial hold' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;

            IF (OLD.id, OLD.user_id, OLD.seat_id, OLD.held_at, OLD.expires_at)
               IS DISTINCT FROM
               (NEW.id, NEW.user_id, NEW.seat_id, NEW.held_at, NEW.expires_at) THEN
                RAISE EXCEPTION 'immutable hold fields' USING ERRCODE = '23514';
            END IF;
            IF OLD.status <> 'HELD' OR NEW.status NOT IN ('CONFIRMED', 'CANCELLED', 'EXPIRED') THEN
                RAISE EXCEPTION 'invalid hold transition' USING ERRCODE = '23514';
            END IF;
            NEW.resolved_at := clock_timestamp();
            IF (NEW.status = 'EXPIRED') <> (NEW.resolved_at >= OLD.expires_at) THEN
                RAISE EXCEPTION 'hold deadline conflict' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER trg_reservation_transition
        BEFORE INSERT OR UPDATE ON reservations
        FOR EACH ROW EXECUTE FUNCTION guard_reservation_transition()
    """)


def downgrade() -> None:
    op.drop_table("reservations")
    op.execute("DROP FUNCTION guard_reservation_transition()")
