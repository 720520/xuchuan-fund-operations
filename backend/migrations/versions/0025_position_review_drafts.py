"""Persist manually verified missing-holder reasons alongside review drafts."""
from alembic import op
import sqlalchemy as sa
revision = '0025'
down_revision = '0024'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('position_changes', sa.Column('missing_reason', sa.String(30), nullable=True))


def downgrade():
    raise RuntimeError('核对原因属于业务记录，不支持破坏性回滚')
