"""Durable, resumable extraction of immutable attachment packages."""
from alembic import op
import sqlalchemy as sa
revision = '0026'
down_revision = '0025'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('archive_extraction_jobs',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('manager_id', sa.String(36), sa.ForeignKey('managers.id'), nullable=False),
        sa.Column('document_id', sa.String(36), nullable=False, unique=True),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('results', sa.JSON(), nullable=False),
        sa.Column('error', sa.String(500)),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('password_ciphertext', sa.Text()),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.String(40), nullable=False),
        sa.Column('updated_at', sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(['document_id', 'manager_id'], ['documents.id', 'documents.manager_id']),
        sa.CheckConstraint("status IN ('queued', 'succeeded', 'needs_review')", name='archive_extraction_status'),
    )
    op.create_index('ix_archive_extraction_jobs_manager_id', 'archive_extraction_jobs', ['manager_id'])
    op.create_index('ix_archive_extraction_due', 'archive_extraction_jobs', ['status', 'created_at', 'id'])


def downgrade():
    raise RuntimeError('解压记录与来源链需要保留，不支持破坏性回滚')
