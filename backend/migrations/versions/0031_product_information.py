"""Product information and operational notes live with the product."""
from alembic import op
import sqlalchemy as sa

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("products", sa.Column("established_on", sa.String(10), nullable=True))
    op.add_column("products", sa.Column("filing_code", sa.String(80), nullable=True))
    op.add_column("products", sa.Column("product_notes", sa.Text(), nullable=True))


def downgrade():
    raise RuntimeError("产品信息及备注须保留")
