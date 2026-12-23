"""Version seat edits and require enabled seats for active reservations."""

import sqlalchemy as sa
from alembic import op

revision = "0004_seat_version"
down_revision = "0003_access_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "seats",
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.create_check_constraint("ck_seats_version", "seats", "version > 0")
    op.create_unique_constraint("uq_seats_id_enabled", "seats", ["id", "is_enabled"])
    op.add_column(
        "reservations",
        sa.Column(
            "requires_enabled",
            sa.Boolean(),
            sa.Computed(
                "CASE WHEN status IN ('HELD', 'CONFIRMED') THEN true END",
                persisted=True,
            ),
            nullable=True,
        ),
    )
    # MATCH SIMPLE skips the composite key for history. The original seat FK stays.
    op.create_foreign_key(
        "fk_reservations_seat_enabled",
        "reservations",
        "seats",
        ["seat_id", "requires_enabled"],
        ["id", "is_enabled"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_reservations_seat_enabled", "reservations", type_="foreignkey"
    )
    op.drop_column("reservations", "requires_enabled")
    op.drop_constraint("uq_seats_id_enabled", "seats", type_="unique")
    op.drop_constraint("ck_seats_version", "seats", type_="check")
    op.drop_column("seats", "version")
