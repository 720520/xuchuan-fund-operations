from sqlalchemy import Column, String, Integer, JSON, ForeignKey, ForeignKeyConstraint, UniqueConstraint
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
