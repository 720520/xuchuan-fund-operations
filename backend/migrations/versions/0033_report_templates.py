"""Reusable personal layouts and idempotent batch creation."""
from alembic import op
from app.weekly_reports.models import WeeklyReportTemplate, WeeklyReportTemplateVersion, WeeklyReportCreation
from app.immutability import install_guards

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade():
    for model in (WeeklyReportTemplate, WeeklyReportTemplateVersion, WeeklyReportCreation):
        model.__table__.create(op.get_bind())
    install_guards(op.get_bind(), tables=("weekly_report_template_versions", "weekly_report_creations"))


def downgrade():
    raise RuntimeError("模板历史和报告生成记录须保留")
