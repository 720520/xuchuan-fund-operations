"""Versioned weekly report drafts and exports."""
from alembic import op
from app.weekly_reports.models import WeeklyReportDraft, WeeklyReportVersion, WeeklyReportExport
from app.immutability import install_guards

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade():
    for model in [WeeklyReportDraft, WeeklyReportVersion, WeeklyReportExport]:
        model.__table__.create(op.get_bind())
    install_guards(op.get_bind(), tables=("weekly_report_versions", "weekly_report_exports"))


def downgrade():
    raise RuntimeError("已保存周报版本与导出记录须保留")
