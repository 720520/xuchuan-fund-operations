from sqlalchemy import Column, String, Integer, JSON, Text, ForeignKey, ForeignKeyConstraint, UniqueConstraint
from ..db import Base, now, uid


class WeeklyReportDraft(Base):
    __tablename__ = "weekly_report_drafts"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    product_id = Column(String(36), nullable=False)
    share_id = Column(String(36), nullable=False)
    report_date = Column(String(10), nullable=False)
    revision = Column(Integer, nullable=False, default=1)
    created_at = Column(String(40), nullable=False, default=now)
    updated_at = Column(String(40), nullable=False, default=now)
    __table_args__ = (ForeignKeyConstraint(["share_id", "manager_id", "product_id"],
        ["share_classes.id", "share_classes.manager_id", "share_classes.product_id"]),)


class WeeklyReportVersion(Base):
    __tablename__ = "weekly_report_versions"
    draft_id = Column(ForeignKey("weekly_report_drafts.id"), primary_key=True)
    revision = Column(Integer, primary_key=True)
    snapshot = Column(JSON, nullable=False)
    content = Column(JSON, nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), nullable=False, default=now)


class WeeklyReportExport(Base):
    __tablename__ = "weekly_report_exports"
    id = Column(String(36), primary_key=True, default=uid)
    draft_id = Column(String(36), nullable=False)
    revision = Column(Integer, nullable=False)
    manifest = Column(JSON, nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), nullable=False, default=now)
    __table_args__ = (ForeignKeyConstraint(["draft_id", "revision"],
        ["weekly_report_versions.draft_id", "weekly_report_versions.revision"]),)


class WeeklyReportTemplate(Base):
    __tablename__ = "weekly_report_templates"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    owner_id = Column(ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    revision = Column(Integer, nullable=False, default=1)
    updated_at = Column(String(40), nullable=False, default=now)


class WeeklyReportTemplateVersion(Base):
    __tablename__ = "weekly_report_template_versions"
    template_id = Column(ForeignKey("weekly_report_templates.id"), primary_key=True)
    revision = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False)
    canvas = Column(JSON, nullable=False)
    created_at = Column(String(40), nullable=False, default=now)


class WeeklyReportCreation(Base):
    """Idempotency record for retrying individual items in a batch."""
    __tablename__ = "weekly_report_creations"
    request_id = Column(String(36), primary_key=True)
    owner_id = Column(ForeignKey("users.id"), nullable=False)
    manager_id = Column(ForeignKey("managers.id"), nullable=False)
    draft_id = Column(ForeignKey("weekly_report_drafts.id"), nullable=False)
    payload_hash = Column(String(64), nullable=False)


class ReportMetricDefinition(Base):
    __tablename__ = "report_metric_definitions"
    key = Column(String(50), primary_key=True)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    name = Column(String(80), nullable=False)
    unit = Column(String(12), nullable=False, default="")
    decimals = Column(Integer, nullable=False, default=2)
    description = Column(String(1000), nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), nullable=False, default=now)
    __table_args__ = (UniqueConstraint("manager_id", "name"),)


class ReportMetricCell(Base):
    __tablename__ = "report_metric_cells"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False)
    product_id = Column(String(36), nullable=False)
    share_id = Column(String(36), nullable=False)
    report_date = Column(String(10), nullable=False)
    metric_key = Column(String(50), nullable=False)
    revision = Column(Integer, nullable=False, default=0)
    value = Column(String(80), nullable=True)
    source_note = Column(Text, nullable=False, default="")
    decision = Column(String(20), nullable=False, default="submitted")
    source_fingerprint = Column(String(64), nullable=True)
    review_note = Column(Text, nullable=False, default="")
    reviewed_by = Column(ForeignKey("users.id"), nullable=True)
    reviewed_at = Column(String(40), nullable=True)
    updated_at = Column(String(40), nullable=False, default=now)
    __table_args__ = (
        ForeignKeyConstraint(["share_id", "manager_id", "product_id"],
            ["share_classes.id", "share_classes.manager_id", "share_classes.product_id"]),
        UniqueConstraint("share_id", "report_date", "metric_key"),
    )


class ReportMetricEvent(Base):
    __tablename__ = "report_metric_events"
    cell_id = Column(ForeignKey("report_metric_cells.id"), primary_key=True)
    revision = Column(Integer, primary_key=True)
    kind = Column(String(20), nullable=False)
    payload = Column(JSON, nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), nullable=False, default=now)


class ReportPlan(Base):
    """Immutable manager settings. The schedule points to the current revision."""
    __tablename__ = "report_plans"
    manager_id = Column(ForeignKey("managers.id"), primary_key=True)
    revision = Column(Integer, primary_key=True)
    config = Column(JSON, nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)


class ReportSchedule(Base):
    __tablename__ = "report_schedules"
    manager_id = Column(ForeignKey("managers.id"), primary_key=True)
    revision = Column(Integer, nullable=False)
    next_at = Column(String(40), nullable=True, index=True)
    __table_args__ = (ForeignKeyConstraint(["manager_id", "revision"],
        ["report_plans.manager_id", "report_plans.revision"]),)


class ReportIndex(Base):
    """An imported series is immutable. Corrections receive a new id."""
    __tablename__ = "report_indices"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    name = Column(String(80), nullable=False)
    source = Column(String(500), nullable=False)
    points = Column(JSON, nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)


class PublicationJob(Base):
    __tablename__ = "publication_jobs"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    plan_revision = Column(Integer, nullable=False)
    start_date = Column(String(10))
    report_date = Column(String(10), nullable=False)
    period = Column(String(16), nullable=False)
    layout = Column(String(16), nullable=False)
    shares = Column(JSON, nullable=False)
    title = Column(String(300), nullable=False)
    batch_id = Column(String(36), nullable=False, index=True)
    identity = Column(String(64), unique=True, nullable=False)
    state = Column(String(24), nullable=False, default="queued")
    message = Column(Text, nullable=False, default="")
    attempts = Column(Integer, nullable=False, default=0)
    token = Column(String(36))
    next_at = Column(String(40), nullable=False, default=now, index=True)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    reviewed_by = Column(ForeignKey("users.id"))
    reviewed_at = Column(String(40))
    review_note = Column(Text)
    __table_args__ = (ForeignKeyConstraint(["manager_id", "plan_revision"],
        ["report_plans.manager_id", "report_plans.revision"]),)


class PublicationArtifact(Base):
    __tablename__ = "publication_artifacts"
    job_id = Column(ForeignKey("publication_jobs.id"), primary_key=True)
    snapshot = Column(JSON, nullable=False)
    manifest = Column(JSON, nullable=False)
    storage_id = Column(String(36), nullable=False, unique=True)
    created_at = Column(String(40), default=now, nullable=False)
