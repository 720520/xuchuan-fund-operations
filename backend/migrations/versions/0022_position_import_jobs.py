"""Durable holding-import discovery and retry state; originals are untouched."""
import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "position_import_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("document_id", sa.String(36), nullable=False, unique=True),
        sa.Column("source_mail_item_id", sa.String(36), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("total_attempts", sa.Integer(), nullable=False),
        sa.Column("retry_round", sa.Integer(), nullable=False),
        sa.Column("next_retry_at", sa.String(40)),
        sa.Column("last_attempt_at", sa.String(40)),
        sa.Column("completed_at", sa.String(40)),
        sa.Column("error_code", sa.String(80)),
        sa.Column("error_message", sa.Text(), nullable=False),
        sa.Column("summary", sa.JSON(), nullable=False),
        sa.Column("rows", sa.JSON(), nullable=False),
        sa.Column("attempt_history", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["document_id", "manager_id"], ["documents.id", "documents.manager_id"]),
        sa.ForeignKeyConstraint(["source_mail_item_id", "manager_id"], ["mail_items.id", "mail_items.manager_id"]),
        sa.CheckConstraint("status IN ('queued','retry_wait','succeeded','needs_review','unsupported')", name="ck_position_import_status"),
        sa.CheckConstraint("attempts >= 0 AND attempts <= 3 AND total_attempts >= attempts AND retry_round >= 1", name="ck_position_import_attempts"),
    )
    op.create_index("ix_position_import_jobs_manager_id", "position_import_jobs", ["manager_id"])
    op.create_index("ix_position_import_due", "position_import_jobs", ["status", "next_retry_at", "created_at", "id"])
    # Backfill runs in bounded worker batches, never in a long migration transaction.


def downgrade():
    raise RuntimeError("保留持仓导入行结果与重试历史，不支持破坏性回滚")
