"""Field-level NAV provenance, retaining all original observations."""
from alembic import op
import sqlalchemy as sa

revision = '0028'
down_revision = '0027'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('nav_sources',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('manager_id', sa.String(36), nullable=False),
        sa.Column('share_id', sa.String(36), nullable=False),
        sa.Column('valuation_date', sa.String(10), nullable=False),
        sa.Column('record_id', sa.String(36), nullable=False),
        sa.Column('document_id', sa.String(36), nullable=False),
        sa.Column('row_key', sa.String(100), nullable=False),
        sa.Column('values', sa.JSON(), nullable=False),
        sa.Column('parser_version', sa.String(80)),
        sa.Column('created_at', sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(['record_id','manager_id','share_id','valuation_date'],
            ['nav_records.id','nav_records.manager_id','nav_records.share_id','nav_records.valuation_date']),
        sa.ForeignKeyConstraint(['document_id','manager_id'],['documents.id','documents.manager_id']),
        sa.UniqueConstraint('record_id','document_id','row_key'),
    )
    op.create_index('ix_nav_sources_record_id', 'nav_sources', ['record_id'])
    bind = op.get_bind()
    if bind.dialect.name == 'postgresql':
        bind.execute(sa.text('CREATE TRIGGER nav_sources_immutable BEFORE UPDATE OR DELETE ON nav_sources FOR EACH ROW EXECUTE FUNCTION reject_evidence_mutation()'))
    elif bind.dialect.name == 'sqlite':
        for action in ['UPDATE','DELETE']:
            bind.execute(sa.text(f"CREATE TRIGGER nav_sources_no_{action.lower()} BEFORE {action} ON nav_sources BEGIN SELECT RAISE(ABORT, 'append-only evidence'); END"))


def downgrade():
    raise RuntimeError('净值来源依据须保留，不支持破坏性回滚')
