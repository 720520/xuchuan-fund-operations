"""Add empty company and product information lists."""

import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "library_info",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), sa.ForeignKey("managers.id"), nullable=False),
        sa.Column("product_id", sa.String(36), nullable=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["product_id", "manager_id"], ["products.id", "products.manager_id"]),
    )
    op.create_index("ix_library_info_scope", "library_info", ["manager_id", "product_id", "created_at"])


def downgrade():
    raise RuntimeError("保留公司和产品的自定义常用信息")
