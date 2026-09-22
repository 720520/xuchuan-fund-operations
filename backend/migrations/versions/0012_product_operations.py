"""Persist custodian portals and explicitly maintained product opening schedules."""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    for name, length in [("custodian_name", 100), ("custodian_url", 1000),
                         ("next_open_date", 10), ("opening_kind", 20),
                         ("materials_due_at", 19)]:
        op.add_column("products", sa.Column(name, sa.String(length), nullable=True))
    op.add_column("products", sa.Column("opening_note", sa.Text(), nullable=True))
    op.add_column("products", sa.Column("operations_revision", sa.Integer(),
                                       nullable=False, server_default="1"))


def downgrade():
    raise RuntimeError("业务留痕迁移不可回滚；请从经过验证的备份恢复")
