"""Persist idempotency keys and committed hold responses."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005_idempotency_keys"
down_revision = "0004_seat_version"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "idempotency_keys",
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", name="fk_idempotency_user", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("operation", sa.String(32), primary_key=True),
        sa.Column("key", sa.String(128), primary_key=True),
        sa.Column("request_hash", sa.LargeBinary(), nullable=False),
        sa.Column("response_body", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "octet_length(request_hash) = 32", name="ck_idempotency_hash"
        ),
        sa.CheckConstraint("length(key) BETWEEN 1 AND 128", name="ck_idempotency_key"),
        sa.CheckConstraint("expires_at > created_at", name="ck_idempotency_expiry"),
    )
    op.create_index("ix_idempotency_expiry", "idempotency_keys", ["expires_at"])


def downgrade() -> None:
    op.drop_table("idempotency_keys")
