"""Add persistent material baskets and immutable ZIP export records."""

import sqlalchemy as sa
from alembic import op


revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "material_baskets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), sa.ForeignKey("managers.id"), nullable=False),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.UniqueConstraint("manager_id", "user_id"),
        sa.UniqueConstraint("id", "manager_id"),
    )
    op.create_index("ix_material_baskets_manager_id", "material_baskets", ["manager_id"])
    op.create_index("ix_material_baskets_user_id", "material_baskets", ["user_id"])
    op.create_table(
        "material_basket_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("basket_id", sa.String(36), sa.ForeignKey("material_baskets.id"), nullable=False),
        sa.Column("version_id", sa.String(36), sa.ForeignKey("material_versions.id"), nullable=False),
        sa.Column("added_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("basket_id", "version_id"),
    )
    op.create_index("ix_material_basket_items_manager_id", "material_basket_items", ["manager_id"])
    op.create_index("ix_material_basket_items_basket_id", "material_basket_items", ["basket_id"])
    op.create_index("ix_material_basket_items_version_id", "material_basket_items", ["version_id"])
    op.create_table(
        "material_exports",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), sa.ForeignKey("managers.id"), nullable=False),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("storage_key", sa.String(200), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("manifest_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("id", "manager_id"),
    )
    op.create_index("ix_material_exports_manager_id", "material_exports", ["manager_id"])
    op.create_index("ix_material_exports_user_id", "material_exports", ["user_id"])


def downgrade():
    raise RuntimeError("资料篮子和历史导出记录不可通过回滚删除；请使用验证过的备份")
