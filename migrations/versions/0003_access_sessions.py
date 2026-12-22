"""Create expiring bearer sessions. Store only a token digest."""

import sqlalchemy as sa
from alembic import op

revision = "0003_access_sessions"
down_revision = "0002_reservations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "access_sessions",
        sa.Column("token_digest", sa.LargeBinary(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", name="fk_access_user", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("octet_length(token_digest) = 32", name="ck_access_digest"),
        sa.CheckConstraint("expires_at > created_at", name="ck_access_expiry"),
    )
    op.create_index("ix_access_user", "access_sessions", ["user_id"])
    op.create_index("ix_access_expiry", "access_sessions", ["expires_at"])


def downgrade() -> None:
    op.drop_table("access_sessions")
