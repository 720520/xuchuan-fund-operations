"""Verified share codes remain attached to their fund."""
from alembic import op
import sqlalchemy as sa
revision = '0030'
down_revision = '0029'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('product_code_aliases',
        sa.Column('manager_id',sa.String(36),sa.ForeignKey('managers.id'),primary_key=True),
        sa.Column('code',sa.String(80),primary_key=True),
        sa.Column('product_id',sa.String(36),nullable=False),
        sa.Column('share_id',sa.String(36),nullable=False),
        sa.Column('source_product_id',sa.String(36),sa.ForeignKey('products.id')),
        sa.Column('reason',sa.Text(),nullable=False),
        sa.Column('created_at',sa.String(40),nullable=False),
        sa.ForeignKeyConstraint(['share_id','manager_id','product_id'],
                                ['share_classes.id','share_classes.manager_id','share_classes.product_id']))


def downgrade():
    raise RuntimeError('已确认的份额代码归属及审计须保留')
