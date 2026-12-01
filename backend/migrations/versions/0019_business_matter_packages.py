"""Add immutable single-matter evidence packages."""

import sqlalchemy as sa
from alembic import op


revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "business_matter_packages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("business_matter_id", sa.String(36), nullable=False),
        sa.Column("matter_revision", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.String(240), nullable=False),
        sa.Column("filename", sa.String(240), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column("manifest_json", sa.JSON(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(
            ["business_matter_id", "manager_id"],
            ["business_matters.id", "business_matters.manager_id"],
        ),
        sa.UniqueConstraint("id", "manager_id"),
        sa.CheckConstraint("matter_revision > 0", name="ck_business_matter_package_revision"),
        sa.CheckConstraint("size >= 0", name="ck_business_matter_package_size"),
        sa.CheckConstraint("item_count >= 0", name="ck_business_matter_package_items"),
    )
    op.create_index("ix_business_matter_packages_manager_id", "business_matter_packages", ["manager_id"])
    op.create_index("ix_business_matter_packages_business_matter_id", "business_matter_packages", ["business_matter_id"])

    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE TRIGGER business_matter_packages_immutable BEFORE UPDATE OR DELETE ON business_matter_packages FOR EACH ROW EXECUTE FUNCTION reject_evidence_mutation()")
    else:
        op.execute("CREATE TRIGGER business_matter_packages_no_update BEFORE UPDATE ON business_matter_packages BEGIN SELECT RAISE(ABORT, 'append-only evidence'); END")
        op.execute("CREATE TRIGGER business_matter_packages_no_delete BEFORE DELETE ON business_matter_packages BEGIN SELECT RAISE(ABORT, 'append-only evidence'); END")


def downgrade():
    raise RuntimeError("单笔业务证据包属于不可变历史证据，不允许破坏性回滚")
