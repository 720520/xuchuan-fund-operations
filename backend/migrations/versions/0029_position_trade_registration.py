"""Register a reviewed confirmation alongside its holding change."""
from alembic import op
import sqlalchemy as sa
revision = '0029'
down_revision = '0028'
branch_labels = None
depends_on = None

def upgrade():
    op.add_column('position_changes', sa.Column('transaction_details', sa.JSON(), nullable=False, server_default=sa.text("'{}'")))

def downgrade():
    raise RuntimeError('确认单登记事实及核对草稿须保留，不支持破坏性回滚')
