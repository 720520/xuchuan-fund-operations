"""Optional requested start for a manual report. Existing jobs retain their original scope."""

import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade():
    # 0035 creates this table from the current ORM on a new installation.
    columns = sa.inspect(op.get_bind()).get_columns("publication_jobs")
    if not any(c["name"] == "start_date" for c in columns):
        op.add_column("publication_jobs", sa.Column("start_date", sa.String(10), nullable=True))


def downgrade():
    raise RuntimeError("保留已生成报告的自选开始日期")
