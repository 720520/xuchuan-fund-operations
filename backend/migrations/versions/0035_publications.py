"""Versioned policy, scheduled publication queue and frozen reports."""

from alembic import op
from app.immutability import install_guards
from app.weekly_reports.models import (
    PublicationArtifact,
    PublicationJob,
    ReportIndex,
    ReportPlan,
    ReportSchedule,
)

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade():
    for model in (ReportPlan, ReportSchedule, ReportIndex, PublicationJob, PublicationArtifact):
        model.__table__.create(op.get_bind())
    install_guards(op.get_bind(), tables=("report_plans", "report_indices", "publication_artifacts"))


def downgrade():
    raise RuntimeError("保留报表资料版本、任务及已生成的历史报告")
