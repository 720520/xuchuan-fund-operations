"""Simple original-file opening folders and independent business work status."""
import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("business_matters", sa.Column("work_status", sa.String(20), nullable=False, server_default="pending"))
    op.execute("UPDATE business_matters SET work_status = CASE WHEN status='completed' THEN 'completed' WHEN status IN ('failed','withdrawn') THEN 'cancelled' ELSE 'pending' END")
    op.create_table(
        "opening_folders",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("product_id", sa.String(36), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("document_ids", sa.JSON(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("id", "manager_id"),
        sa.ForeignKeyConstraint(["product_id", "manager_id"], ["products.id", "products.manager_id"]),
    )
    op.create_index("ix_opening_folders_manager_id", "opening_folders", ["manager_id"])
    op.create_table(
        "opening_folder_exports",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("folder_id", sa.String(36), nullable=False),
        sa.Column("folder_revision", sa.Integer(), nullable=False),
        sa.Column("filename", sa.String(240), nullable=False),
        sa.Column("storage_key", sa.String(240), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("manifest_json", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(["folder_id", "manager_id"], ["opening_folders.id", "opening_folders.manager_id"]),
    )
    op.create_index("ix_opening_folder_exports_folder_id", "opening_folder_exports", ["folder_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE TRIGGER opening_folder_exports_immutable BEFORE UPDATE OR DELETE ON opening_folder_exports FOR EACH ROW EXECUTE FUNCTION reject_evidence_mutation()")
    else:
        for action in ("UPDATE", "DELETE"):
            op.execute(f"CREATE TRIGGER opening_folder_exports_no_{action.lower()} BEFORE {action} ON opening_folder_exports BEGIN SELECT RAISE(ABORT, 'append-only evidence'); END")


def downgrade():
    raise RuntimeError("保留开户资料包与业务工作记录，不支持破坏性回滚")
