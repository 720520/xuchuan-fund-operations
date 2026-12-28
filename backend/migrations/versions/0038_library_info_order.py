"""Keep the display order of company and product information."""

import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("library_info", sa.Column("position", sa.Integer(), nullable=True))


def downgrade():
    raise RuntimeError("保留公司和产品的常用信息排序")
