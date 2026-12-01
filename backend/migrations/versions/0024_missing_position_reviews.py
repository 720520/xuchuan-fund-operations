"""Missing investors are review evidence, never zero holding facts."""
from alembic import op
import sqlalchemy as sa
revision = '0024'
down_revision = '0023'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('position_changes') as batch:
        batch.alter_column('after_snapshot_id', existing_type=sa.String(36), nullable=True)
        batch.add_column(sa.Column('missing_key', sa.String(36), nullable=True))
        batch.add_column(sa.Column('missing_document_id', sa.String(36), nullable=True))
        batch.add_column(sa.Column('missing_as_of_date', sa.String(10), nullable=True))
        batch.create_unique_constraint('uq_position_change_missing_key', ['missing_key'])
        batch.create_foreign_key('fk_position_change_missing_document', 'documents', ['missing_document_id','manager_id'], ['id','manager_id'])
        batch.create_check_constraint('ck_position_change_evidence', '(after_snapshot_id IS NOT NULL AND missing_key IS NULL AND missing_document_id IS NULL AND missing_as_of_date IS NULL) OR (after_snapshot_id IS NULL AND missing_key = before_snapshot_id AND missing_key IS NOT NULL AND missing_document_id IS NOT NULL AND missing_as_of_date IS NOT NULL)')


def downgrade():
    raise RuntimeError('保留未列示核对记录，不支持破坏性回滚')
