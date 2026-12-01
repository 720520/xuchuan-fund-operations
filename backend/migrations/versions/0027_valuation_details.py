"""Immutable account-level valuations, provenance and explicit version choice."""
from alembic import op
import sqlalchemy as sa

revision = '0027'
down_revision = '0026'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('valuation_snapshots',
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('manager_id',sa.String(36),sa.ForeignKey('managers.id'),nullable=False),
        sa.Column('product_id',sa.String(36),nullable=False),
        sa.Column('valuation_date',sa.String(10),nullable=False),
        sa.Column('fingerprint',sa.String(64),nullable=False),
        sa.Column('document_id',sa.String(36),nullable=False),
        sa.Column('parser_version',sa.String(40),nullable=False),
        sa.Column('payload',sa.JSON(),nullable=False),
        sa.Column('valid',sa.Boolean(),nullable=False),
        sa.Column('created_at',sa.String(40),nullable=False),
        sa.ForeignKeyConstraint(['product_id','manager_id'],['products.id','products.manager_id']),
        sa.ForeignKeyConstraint(['document_id','manager_id'],['documents.id','documents.manager_id']),
        sa.UniqueConstraint('id','manager_id'),
        sa.UniqueConstraint('id','manager_id','product_id','valuation_date'),
        sa.UniqueConstraint('product_id','valuation_date','fingerprint'),
    )
    op.create_index('ix_valuation_product_date','valuation_snapshots',['product_id','valuation_date'])
    op.create_table('valuation_imports',
        sa.Column('document_id',sa.String(36),primary_key=True),
        sa.Column('manager_id',sa.String(36),sa.ForeignKey('managers.id'),nullable=False),
        sa.Column('snapshot_id',sa.String(36)),
        sa.Column('status',sa.String(20),nullable=False),
        sa.Column('error',sa.String(500)),
        sa.Column('updated_at',sa.String(40),nullable=False),
        sa.ForeignKeyConstraint(['document_id','manager_id'],['documents.id','documents.manager_id']),
        sa.ForeignKeyConstraint(['snapshot_id','manager_id'],['valuation_snapshots.id','valuation_snapshots.manager_id']),
        sa.CheckConstraint("status IN ('queued', 'succeeded', 'needs_review')",name='ck_valuation_import_status'),
    )
    op.create_index('ix_valuation_import_due','valuation_imports',['status','updated_at'])
    op.create_table('valuation_selections',
        sa.Column('product_id',sa.String(36),primary_key=True),
        sa.Column('valuation_date',sa.String(10),primary_key=True),
        sa.Column('manager_id',sa.String(36),sa.ForeignKey('managers.id'),nullable=False),
        sa.Column('snapshot_id',sa.String(36)),
        sa.Column('status',sa.String(20),nullable=False),
        sa.Column('revision',sa.Integer(),nullable=False),
        sa.Column('updated_at',sa.String(40),nullable=False),
        sa.ForeignKeyConstraint(['product_id','manager_id'],['products.id','products.manager_id']),
        sa.ForeignKeyConstraint(['snapshot_id','manager_id','product_id','valuation_date'],['valuation_snapshots.id','valuation_snapshots.manager_id','valuation_snapshots.product_id','valuation_snapshots.valuation_date']),
        sa.CheckConstraint("status IN ('ready', 'conflict', 'needs_review')",name='ck_valuation_selection_status'),
    )
    bind=op.get_bind()
    if bind.dialect.name=='postgresql':
        bind.execute(sa.text('CREATE TRIGGER valuation_snapshots_immutable BEFORE UPDATE OR DELETE ON valuation_snapshots FOR EACH ROW EXECUTE FUNCTION reject_evidence_mutation()'))
    elif bind.dialect.name=='sqlite':
        for action in ['UPDATE','DELETE']:
            bind.execute(sa.text(f"CREATE TRIGGER valuation_snapshots_no_{action.lower()} BEFORE {action} ON valuation_snapshots BEGIN SELECT RAISE(ABORT, 'append-only evidence'); END"))


def downgrade():
    raise RuntimeError('估值原始快照及版本选择须保留，不支持破坏性回滚')
