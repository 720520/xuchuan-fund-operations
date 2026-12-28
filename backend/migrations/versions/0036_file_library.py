"""Company and product folders, initially empty."""

from alembic import op
from app.models import LibraryEntry

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade():
    LibraryEntry.__table__.create(op.get_bind())


def downgrade():
    raise RuntimeError("保留公司及产品资料夹中的目录和原件关联")
