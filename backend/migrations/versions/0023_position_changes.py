"""Position-change follow-ups; existing holding history becomes the baseline."""
from datetime import datetime, timezone
import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("position_change_watches",
        sa.Column("manager_id", sa.String(36), sa.ForeignKey("managers.id"), primary_key=True),
        sa.Column("started_at", sa.String(40), nullable=False))
    op.execute(sa.text("INSERT INTO position_change_watches (manager_id, started_at) SELECT id, :started FROM managers").bindparams(started=datetime.now(timezone.utc).isoformat()))
    op.create_table("position_changes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), sa.ForeignKey("managers.id"), nullable=False),
        sa.Column("investor_id", sa.String(36), nullable=False),
        sa.Column("product_id", sa.String(36), nullable=False),
        sa.Column("share_id", sa.String(36)),
        sa.Column("before_snapshot_id", sa.String(36), nullable=False),
        sa.Column("after_snapshot_id", sa.String(36), nullable=False, unique=True),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("business_type", sa.String(30)),
        sa.Column("confirmation_date", sa.String(10)),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("review_reason", sa.String(100)),
        sa.Column("completed_by", sa.String(36), sa.ForeignKey("users.id")),
        sa.Column("completed_at", sa.String(40)),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.UniqueConstraint("id", "manager_id"),
        sa.ForeignKeyConstraint(["investor_id", "manager_id"], ["investors.id", "investors.manager_id"]),
        sa.ForeignKeyConstraint(["product_id", "manager_id"], ["products.id", "products.manager_id"]),
        sa.ForeignKeyConstraint(["share_id", "manager_id", "product_id"], ["share_classes.id", "share_classes.manager_id", "share_classes.product_id"]),
        sa.ForeignKeyConstraint(["before_snapshot_id", "manager_id"], ["investor_position_snapshots.id", "investor_position_snapshots.manager_id"]),
        sa.ForeignKeyConstraint(["after_snapshot_id", "manager_id"], ["investor_position_snapshots.id", "investor_position_snapshots.manager_id"]),
        sa.CheckConstraint("status IN ('needs_document','needs_review','completed')", name="ck_position_change_status"))
    for key in ("manager_id", "product_id"):
        op.create_index(f"ix_position_changes_{key}", "position_changes", [key])
    for name, target, target_table, extras in (
        ("position_change_documents", "document_id", "documents", [sa.Column("method", sa.String(20), nullable=False), sa.Column("created_at", sa.String(40), nullable=False)]),
        ("position_change_matters", "matter_id", "business_matters", [sa.Column("rejected", sa.Boolean(), nullable=False)]),
    ):
        op.create_table(name,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("manager_id", sa.String(36), nullable=False),
            sa.Column("change_id", sa.String(36), nullable=False),
            sa.Column(target, sa.String(36), nullable=False), *extras,
            sa.ForeignKeyConstraint(["change_id", "manager_id"], ["position_changes.id", "position_changes.manager_id"]),
            sa.ForeignKeyConstraint([target, "manager_id"], [f"{target_table}.id", f"{target_table}.manager_id"]),
            sa.UniqueConstraint("change_id", target))
        op.create_index(f"ix_{name}_change_id", name, ["change_id"])
    op.create_table("position_confirmations",
        sa.Column("document_id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("records", sa.JSON(), nullable=False),
        sa.Column("error", sa.String(100)),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(["document_id", "manager_id"], ["documents.id", "documents.manager_id"]))
    op.create_index("ix_position_confirmations_manager_id", "position_confirmations", ["manager_id"])


def downgrade():
    raise RuntimeError("保留份额变化与确认单核对记录，不支持破坏性回滚")
