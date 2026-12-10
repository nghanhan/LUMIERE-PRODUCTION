"""customer notification center"""
from alembic import op
import sqlalchemy as sa

revision = "20261209_0022"
down_revision = "20261204_0021"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "notifications",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=180), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("reference_type", sa.String(length=64), nullable=False),
        sa.Column("reference_id", sa.String(length=128), nullable=False),
        sa.Column("is_read", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("customer_id", "type", "reference_type", "reference_id", name="uq_notifications_event"),
    )
    op.create_index("ix_notifications_customer_read_created", "notifications", ["customer_id", "is_read", "created_at"])
    op.create_index("ix_notifications_customer_created", "notifications", ["customer_id", "created_at"])


def downgrade():
    op.drop_index("ix_notifications_customer_created", table_name="notifications")
    op.drop_index("ix_notifications_customer_read_created", table_name="notifications")
    op.drop_table("notifications")
