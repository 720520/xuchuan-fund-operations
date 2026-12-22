"""Report metric definitions, dated values and append-only review evidence."""
from alembic import op
from app.weekly_reports.models import ReportMetricDefinition, ReportMetricCell, ReportMetricEvent
from app.immutability import install_guards

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade():
    for model in (ReportMetricDefinition, ReportMetricCell, ReportMetricEvent):
        model.__table__.create(op.get_bind())
    install_guards(op.get_bind(), tables=("report_metric_definitions", "report_metric_events"))


def downgrade():
    raise RuntimeError("指标定义、录入及核对记录须保留")
