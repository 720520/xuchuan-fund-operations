from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)

from .db import Base, now, uid


class Group(Base):
    __tablename__ = "groups"
    id = Column(String(36), primary_key=True, default=uid)
    name = Column(String(150), nullable=False)


class Manager(Base):
    __tablename__ = "managers"
    id = Column(String(36), primary_key=True, default=uid)
    group_id = Column(ForeignKey("groups.id"), nullable=False, index=True)
    name = Column(String(150), nullable=False)
    __table_args__ = (UniqueConstraint("group_id", "name"),)


class User(Base):
    __tablename__ = "users"
    id = Column(String(36), primary_key=True, default=uid)
    email = Column(String(254), nullable=False, unique=True)
    name = Column(String(80), nullable=False)
    password_hash = Column(Text, nullable=False)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(String(40), default=now, nullable=False)


class Membership(Base):
    __tablename__ = "memberships"
    id = Column(String(36), primary_key=True, default=uid)
    user_id = Column(ForeignKey("users.id"), nullable=False)
    manager_id = Column(ForeignKey("managers.id"), nullable=False)
    roles = Column(JSON, nullable=False, default=list)
    can_download = Column(Boolean, default=False, nullable=False)
    __table_args__ = (UniqueConstraint("user_id", "manager_id"),)


class Session(Base):
    __tablename__ = "sessions"
    token_hash = Column(String(64), primary_key=True)
    user_id = Column(ForeignKey("users.id"), nullable=False)
    expires_at = Column(String(40), nullable=False)


class LoginAttempt(Base):
    __tablename__ = "login_attempts"
    key = Column(String(64), primary_key=True)
    failures = Column(Integer, default=0, nullable=False)
    blocked_until = Column(String(40), nullable=True)


class Product(Base):
    __tablename__ = "products"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    code = Column(String(80), nullable=False)
    name = Column(String(200), nullable=False)
    currency = Column(String(8), default="CNY", nullable=False)
    strategy = Column(String(80), default="", nullable=False)
    custodian_name = Column(String(100), nullable=True)
    custodian_url = Column(String(1000), nullable=True)
    established_on = Column(String(10), nullable=True)
    filing_code = Column(String(80), nullable=True)
    product_notes = Column(Text, nullable=True)
    next_open_date = Column(String(10), nullable=True)
    opening_kind = Column(String(20), nullable=True)
    materials_due_at = Column(String(19), nullable=True)
    opening_note = Column(Text, nullable=True)
    operations_revision = Column(Integer, default=1, nullable=False)
    expected = Column(Boolean, default=True, nullable=False)
    frequency = Column(String(12), default="daily", nullable=False)
    weekday = Column(Integer, default=4, nullable=False)
    cutoff = Column(String(5), default="15:00", nullable=False)
    lifecycle_status = Column(String(20), default="active", nullable=False)
    lifecycle_date = Column(String(10), nullable=True)
    lifecycle_reason = Column(Text, nullable=True)
    lifecycle_updated_at = Column(String(40), nullable=True)
    # Actor referential integrity is preserved in append-only audit_events; keeping
    # this denormalized id avoids rebuilding SQLite's heavily referenced table.
    lifecycle_updated_by = Column(String(36), nullable=True)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        UniqueConstraint("manager_id", "code"),
        UniqueConstraint("id", "manager_id"),
    )


class ProductFiling(Base):
    __tablename__ = "product_filings"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    code = Column(String(80), nullable=False)
    name = Column(String(200), nullable=False)
    currency = Column(String(8), default="CNY", nullable=False)
    strategy = Column(String(80), default="", nullable=False)
    shares = Column(JSON, nullable=False, default=list)
    status = Column(String(20), default="in_progress", nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    product_id = Column(ForeignKey("products.id"), nullable=True)
    created_at = Column(String(40), default=now, nullable=False)
    completed_at = Column(String(40), nullable=True)


class ShareClass(Base):
    __tablename__ = "share_classes"
    id = Column(String(36), primary_key=True, default=uid)
    product_id = Column(String(36), nullable=False)
    manager_id = Column(String(36), nullable=False)
    name = Column(String(80), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        UniqueConstraint("product_id", "name"),
        UniqueConstraint("id", "manager_id", "product_id"),
    )


class ProductCodeAlias(Base):
    """Verified custodian class code; never a second fund registration."""
    __tablename__ = "product_code_aliases"
    manager_id = Column(ForeignKey("managers.id"), primary_key=True)
    code = Column(String(80), primary_key=True)
    product_id = Column(String(36), nullable=False)
    share_id = Column(String(36), nullable=False)
    source_product_id = Column(ForeignKey("products.id"), nullable=True)
    reason = Column(Text, nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (ForeignKeyConstraint(
        ["share_id", "manager_id", "product_id"],
        ["share_classes.id", "share_classes.manager_id", "share_classes.product_id"]),)


class ProductGrant(Base):
    __tablename__ = "product_grants"
    id = Column(String(36), primary_key=True, default=uid)
    user_id = Column(ForeignKey("users.id"), nullable=False)
    product_id = Column(ForeignKey("products.id"), nullable=False)
    __table_args__ = (UniqueConstraint("user_id", "product_id"),)


class ValidationRule(Base):
    __tablename__ = "validation_rules"
    manager_id = Column(ForeignKey("managers.id"), primary_key=True)
    max_nav_change = Column(Numeric(10, 6), nullable=True)
    updated_at = Column(String(40), default=now, nullable=False)


class Document(Base):
    __tablename__ = "documents"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    product_id = Column(String(36), nullable=True)
    filename = Column(String(255), nullable=False)
    sha256 = Column(String(64), nullable=False)
    storage_key = Column(String(200), nullable=False)
    size = Column(Integer, nullable=False)
    media_type = Column(String(100), nullable=False)
    source = Column(String(30), nullable=False)
    uploader_id = Column(ForeignKey("users.id"), nullable=True)
    parent_id = Column(String(36), nullable=True)
    received_at = Column(String(40), default=now, nullable=False)
    metadata_json = Column(JSON, default=dict, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        ForeignKeyConstraint(
            ["parent_id", "manager_id"], ["documents.id", "documents.manager_id"]
        ),
    )


class LibraryInfo(Base):
    """User-entered text shared by a manager or one of its products."""
    __tablename__ = "library_info"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False)
    product_id = Column(String(36), nullable=True)
    name = Column(String(120), nullable=False)
    value = Column(Text, nullable=False)
    position = Column(Integer, nullable=True)
    created_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        Index("ix_library_info_scope", "manager_id", "product_id", "created_at"),
    )


class LibraryEntry(Base):
    """A folder or a display name pointing to an immutable original."""
    __tablename__ = "library_entries"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False)
    product_id = Column(String(36), nullable=True)
    parent_id = Column(String(36), nullable=True)
    document_id = Column(String(36), nullable=True)
    name = Column(String(255), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        ForeignKeyConstraint(
            ["parent_id", "manager_id"], ["library_entries.id", "library_entries.manager_id"]
        ),
        ForeignKeyConstraint(
            ["document_id", "manager_id"], ["documents.id", "documents.manager_id"]
        ),
        CheckConstraint("parent_id IS NULL OR parent_id <> id", name="ck_library_not_self"),
        Index("ix_library_location", "manager_id", "product_id", "parent_id"),
    )


class DocumentMaterial(Base):
    __tablename__ = "document_materials"
    document_id = Column(String(36), primary_key=True)
    manager_id = Column(String(36), nullable=False, index=True)
    category = Column(String(40), nullable=False)
    material_type = Column(String(50), nullable=True)
    title = Column(String(500), nullable=True)
    business_date = Column(String(10), nullable=True)
    period_start = Column(String(10), nullable=True)
    period_end = Column(String(10), nullable=True)
    notes = Column(Text, default="", nullable=False)
    sensitivity = Column(String(30), default="standard", nullable=False)
    status = Column(String(20), default="organized", nullable=False)
    organization_source = Column(String(30), default="manual", nullable=False)
    confirmed_by = Column(ForeignKey("users.id"), nullable=True)
    confirmed_at = Column(String(40), default=now, nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_id", "manager_id"], ["documents.id", "documents.manager_id"]
        ),
        UniqueConstraint("document_id", "manager_id"),
    )


class DocumentMaterialProduct(Base):
    __tablename__ = "document_material_products"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False)
    document_id = Column(String(36), nullable=False)
    product_id = Column(String(36), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_id", "manager_id"],
            ["document_materials.document_id", "document_materials.manager_id"],
        ),
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        UniqueConstraint("document_id", "product_id"),
    )


class Investor(Base):
    __tablename__ = "investors"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    investor_type = Column(String(30), nullable=False)
    display_name = Column(String(200), nullable=False)
    suitability_class = Column(String(20), default="unknown", nullable=False)
    professional_investor_type = Column(String(100), nullable=True)
    certificate_type = Column(String(50), nullable=True)
    certificate_number_ciphertext = Column(Text, nullable=True)
    certificate_number_masked = Column(String(100), nullable=True)
    certificate_valid_until = Column(String(10), nullable=True)
    nationality_or_region = Column(String(100), nullable=True)
    contact_email = Column(String(254), nullable=True)
    contact_phone = Column(String(50), nullable=True)
    specific_object_status = Column(String(20), default="unknown", nullable=False)
    specific_object_confirmed_at = Column(String(10), nullable=True)
    risk_level = Column(String(30), nullable=True)
    risk_assessed_at = Column(String(10), nullable=True)
    risk_expires_at = Column(String(10), nullable=True)
    qualified_material_status = Column(String(20), default="unknown", nullable=False)
    qualified_material_from = Column(String(10), nullable=True)
    qualified_material_until = Column(String(10), nullable=True)
    profile_source_document_id = Column(String(36), nullable=True)
    suitability_source_document_id = Column(String(36), nullable=True)
    status = Column(String(20), default="pending", nullable=False)
    source = Column(String(30), default="manual", nullable=False)
    notes = Column(Text, default="", nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (UniqueConstraint("id", "manager_id"),)


class InvestorProduct(Base):
    __tablename__ = "investor_products"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False)
    investor_id = Column(String(36), nullable=False)
    product_id = Column(String(36), nullable=False)
    status = Column(String(20), default="confirmed", nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["investor_id", "manager_id"], ["investors.id", "investors.manager_id"]
        ),
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        UniqueConstraint("investor_id", "product_id"),
    )


class InvestorShareEvent(Base):
    __tablename__ = "investor_share_events"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    investor_id = Column(String(36), nullable=False, index=True)
    product_id = Column(String(36), nullable=False, index=True)
    share_id = Column(String(36), nullable=True)
    event_type = Column(String(30), nullable=False)
    evidence_stage = Column(String(20), default="notice", nullable=False)
    status = Column(String(20), default="pending", nullable=False, index=True)
    application_date = Column(String(10), nullable=True)
    confirmation_date = Column(String(10), nullable=True)
    effective_date = Column(String(10), nullable=True)
    requested_amount = Column(Numeric(24, 6), nullable=True)
    confirmed_amount = Column(Numeric(24, 6), nullable=True)
    units_delta = Column(Numeric(24, 6), nullable=True)
    unit_nav = Column(Numeric(18, 8), nullable=True)
    fee_amount = Column(Numeric(24, 6), nullable=True)
    balance_after = Column(Numeric(24, 6), nullable=True)
    business_ref = Column(String(150), nullable=True)
    source_mail_item_id = Column(String(36), nullable=True)
    source_document_id = Column(String(36), nullable=True)
    supersedes_event_id = Column(String(36), nullable=True)
    notes = Column(Text, default="", nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    confirmed_by = Column(ForeignKey("users.id"), nullable=True)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    confirmed_at = Column(String(40), nullable=True)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(
            ["investor_id", "manager_id"], ["investors.id", "investors.manager_id"]
        ),
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        ForeignKeyConstraint(
            ["share_id", "manager_id", "product_id"],
            ["share_classes.id", "share_classes.manager_id", "share_classes.product_id"],
        ),
        ForeignKeyConstraint(
            ["source_mail_item_id", "manager_id"],
            ["mail_items.id", "mail_items.manager_id"],
        ),
        ForeignKeyConstraint(
            ["source_document_id", "manager_id"],
            ["documents.id", "documents.manager_id"],
        ),
        ForeignKeyConstraint(
            ["supersedes_event_id", "manager_id"],
            ["investor_share_events.id", "investor_share_events.manager_id"],
        ),
        Index(
            "ix_investor_share_event_timeline",
            "manager_id",
            "investor_id",
            "product_id",
            "effective_date",
        ),
    )


class BusinessMatter(Base):
    """Lightweight subscription/redemption case aggregating dates and evidence."""

    __tablename__ = "business_matters"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    product_id = Column(String(36), nullable=False, index=True)
    investor_id = Column(String(36), nullable=False, index=True)
    share_id = Column(String(36), nullable=True, index=True)
    business_type = Column(String(30), nullable=False)
    status = Column(String(30), default="draft", nullable=False, index=True)
    work_status = Column(String(20), default="pending", server_default="pending", nullable=False)
    open_date = Column(String(10), nullable=True)
    application_date = Column(String(10), nullable=True)
    accepted_date = Column(String(10), nullable=True)
    confirmation_date = Column(String(10), nullable=True)
    payment_date = Column(String(10), nullable=True)
    requested_amount = Column(Numeric(24, 6), nullable=True)
    confirmed_amount = Column(Numeric(24, 6), nullable=True)
    confirmed_shares = Column(Numeric(24, 6), nullable=True)
    fee_amount = Column(Numeric(24, 6), nullable=True)
    external_business_ref = Column(String(150), nullable=True)
    exception_explanation = Column(Text, default="", nullable=False)
    notes = Column(Text, default="", nullable=False)
    operation_rule_version_id = Column(String(36), nullable=True, index=True)
    expected_confirmation_date = Column(String(10), nullable=True)
    expected_payment_date = Column(String(10), nullable=True)
    operation_rule_note = Column(Text, default="", nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    updated_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        ForeignKeyConstraint(
            ["investor_id", "manager_id"], ["investors.id", "investors.manager_id"]
        ),
        ForeignKeyConstraint(
            ["share_id", "manager_id", "product_id"],
            ["share_classes.id", "share_classes.manager_id", "share_classes.product_id"],
        ),
        CheckConstraint(
            "business_type IN ('subscription', 'purchase', 'redemption')",
            name="ck_business_matter_type",
        ),
        CheckConstraint(
            "status IN ('draft', 'applied', 'accepted', 'confirmed', "
            "'payment_pending', 'completed', 'failed', 'withdrawn')",
            name="ck_business_matter_status",
        ),
        Index("ix_business_matter_ref", "manager_id", "external_business_ref"),
    )


class BusinessMatterDocument(Base):
    __tablename__ = "business_matter_documents"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    business_matter_id = Column(String(36), nullable=False, index=True)
    document_id = Column(String(36), nullable=False, index=True)
    evidence_role = Column(String(30), nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_matter_id", "manager_id"],
            ["business_matters.id", "business_matters.manager_id"],
        ),
        ForeignKeyConstraint(
            ["document_id", "manager_id"], ["documents.id", "documents.manager_id"]
        ),
        UniqueConstraint("business_matter_id", "document_id", "evidence_role"),
        CheckConstraint(
            "evidence_role IN ('application', 'acceptance', 'confirmation', "
            "'payment', 'refund', 'other')",
            name="ck_business_matter_document_role",
        ),
    )


class BusinessMatterMail(Base):
    __tablename__ = "business_matter_mails"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    business_matter_id = Column(String(36), nullable=False, index=True)
    mail_item_id = Column(String(36), nullable=False, index=True)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_matter_id", "manager_id"],
            ["business_matters.id", "business_matters.manager_id"],
        ),
        ForeignKeyConstraint(
            ["mail_item_id", "manager_id"], ["mail_items.id", "mail_items.manager_id"]
        ),
        UniqueConstraint("business_matter_id", "mail_item_id"),
    )


class BusinessMatterShareEvent(Base):
    __tablename__ = "business_matter_share_events"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    business_matter_id = Column(String(36), nullable=False, index=True)
    share_event_id = Column(String(36), nullable=False, index=True)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_matter_id", "manager_id"],
            ["business_matters.id", "business_matters.manager_id"],
        ),
        ForeignKeyConstraint(
            ["share_event_id", "manager_id"],
            ["investor_share_events.id", "investor_share_events.manager_id"],
        ),
        UniqueConstraint("business_matter_id", "share_event_id"),
    )


class BusinessMatterTimeline(Base):
    """Append-only business timeline entry."""

    __tablename__ = "business_matter_timeline"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    business_matter_id = Column(String(36), nullable=False, index=True)
    event_type = Column(String(50), nullable=False)
    actor_id = Column(ForeignKey("users.id"), nullable=True)
    occurred_at = Column(String(40), default=now, nullable=False)
    details = Column(JSON, default=dict, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["business_matter_id", "manager_id"],
            ["business_matters.id", "business_matters.manager_id"],
        ),
        Index("ix_business_matter_timeline_order", "business_matter_id", "occurred_at", "id"),
    )


class BusinessMatterPackage(Base):
    """Append-only ZIP frozen to the exact evidence available at generation."""

    __tablename__ = "business_matter_packages"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    business_matter_id = Column(String(36), nullable=False, index=True)
    matter_revision = Column(Integer, nullable=False)
    storage_key = Column(String(240), nullable=False)
    filename = Column(String(240), nullable=False)
    sha256 = Column(String(64), nullable=False)
    size = Column(Integer, nullable=False)
    item_count = Column(Integer, nullable=False)
    manifest_json = Column(JSON, default=dict, nullable=False)
    note = Column(Text, default="", nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(
            ["business_matter_id", "manager_id"],
            ["business_matters.id", "business_matters.manager_id"],
        ),
        CheckConstraint("matter_revision > 0", name="ck_business_matter_package_revision"),
        CheckConstraint("size >= 0", name="ck_business_matter_package_size"),
        CheckConstraint("item_count >= 0", name="ck_business_matter_package_items"),
    )


class InvestorPositionSnapshot(Base):
    __tablename__ = "investor_position_snapshots"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    investor_id = Column(String(36), nullable=False, index=True)
    product_id = Column(String(36), nullable=False, index=True)
    share_id = Column(String(36), nullable=True)
    as_of_date = Column(String(10), nullable=False)
    units = Column(Numeric(24, 6), nullable=False)
    source_mail_item_id = Column(String(36), nullable=True)
    source_document_id = Column(String(36), nullable=True)
    notes = Column(Text, default="", nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(
            ["investor_id", "manager_id"], ["investors.id", "investors.manager_id"]
        ),
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        ForeignKeyConstraint(
            ["share_id", "manager_id", "product_id"],
            ["share_classes.id", "share_classes.manager_id", "share_classes.product_id"],
        ),
        ForeignKeyConstraint(
            ["source_mail_item_id", "manager_id"],
            ["mail_items.id", "mail_items.manager_id"],
        ),
        ForeignKeyConstraint(
            ["source_document_id", "manager_id"],
            ["documents.id", "documents.manager_id"],
        ),
        UniqueConstraint(
            "investor_id", "product_id", "share_id", "as_of_date", "source_document_id"
        ),
    )


class PositionImportJob(Base):
    """Durable per-original holding import; row outcomes survive manual retries."""
    __tablename__ = "position_import_jobs"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    document_id = Column(String(36), nullable=False, unique=True)
    source_mail_item_id = Column(String(36), nullable=False)
    status = Column(String(20), nullable=False, default="queued")
    attempts = Column(Integer, nullable=False, default=0)
    total_attempts = Column(Integer, nullable=False, default=0)
    retry_round = Column(Integer, nullable=False, default=1)
    next_retry_at = Column(String(40), nullable=True)
    last_attempt_at = Column(String(40), nullable=True)
    completed_at = Column(String(40), nullable=True)
    error_code = Column(String(80), nullable=True)
    error_message = Column(Text, nullable=False, default="")
    summary = Column(JSON, nullable=False, default=dict)
    rows = Column(JSON, nullable=False, default=list)
    attempt_history = Column(JSON, nullable=False, default=list)
    created_at = Column(String(40), nullable=False, default=now)
    updated_at = Column(String(40), nullable=False, default=now)
    revision = Column(Integer, nullable=False, default=1)
    __table_args__ = (
        ForeignKeyConstraint(["document_id", "manager_id"], ["documents.id", "documents.manager_id"]),
        ForeignKeyConstraint(["source_mail_item_id", "manager_id"], ["mail_items.id", "mail_items.manager_id"]),
        CheckConstraint("status IN ('queued','retry_wait','succeeded','needs_review','unsupported')", name="ck_position_import_status"),
        CheckConstraint("attempts >= 0 AND attempts <= 3 AND total_attempts >= attempts AND retry_round >= 1", name="ck_position_import_attempts"),
        Index("ix_position_import_due", "status", "next_retry_at", "created_at", "id"),
    )


class InvestorBankAccount(Base):
    __tablename__ = "investor_bank_accounts"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    investor_id = Column(String(36), nullable=False)
    account_name = Column(String(200), nullable=False)
    account_number_ciphertext = Column(Text, nullable=False)
    account_number_masked = Column(String(100), nullable=False)
    bank_name = Column(String(200), nullable=False)
    branch_name = Column(String(300), default="", nullable=False)
    currency = Column(String(10), default="CNY", nullable=False)
    status = Column(String(20), default="active", nullable=False)
    source_document_id = Column(String(36), nullable=True)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(
            ["investor_id", "manager_id"], ["investors.id", "investors.manager_id"]
        ),
        ForeignKeyConstraint(
            ["source_document_id", "manager_id"],
            ["documents.id", "documents.manager_id"],
        ),
    )


class InvestorBankAccountProduct(Base):
    __tablename__ = "investor_bank_account_products"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False)
    bank_account_id = Column(String(36), nullable=False)
    product_id = Column(String(36), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["bank_account_id", "manager_id"],
            ["investor_bank_accounts.id", "investor_bank_accounts.manager_id"],
        ),
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        UniqueConstraint("bank_account_id", "product_id"),
    )


class DocumentMaterialInvestor(Base):
    __tablename__ = "document_material_investors"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False)
    document_id = Column(String(36), nullable=False)
    investor_id = Column(String(36), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_id", "manager_id"],
            ["document_materials.document_id", "document_materials.manager_id"],
        ),
        ForeignKeyConstraint(
            ["investor_id", "manager_id"], ["investors.id", "investors.manager_id"]
        ),
        UniqueConstraint("document_id", "investor_id"),
    )


class LogicalMaterial(Base):
    """A reusable business material, independent from any one archived file."""

    __tablename__ = "logical_materials"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    canonical_name = Column(String(500), nullable=False)
    material_type = Column(String(50), nullable=True)
    sensitivity = Column(String(30), default="standard", nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=True)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        CheckConstraint(
            "sensitivity IN ('standard', 'investor_sensitive')",
            name="ck_logical_material_sensitivity",
        ),
    )


class MaterialVersion(Base):
    """Append-only binding between a logical material and immutable original."""

    __tablename__ = "material_versions"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    logical_material_id = Column(String(36), nullable=False, index=True)
    document_id = Column(String(36), nullable=False, unique=True)
    version_no = Column(Integer, nullable=False)
    source_type = Column(String(30), nullable=False)
    supersedes_version_id = Column(String(36), nullable=True)
    created_by = Column(ForeignKey("users.id"), nullable=True)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id", "logical_material_id"),
        UniqueConstraint("logical_material_id", "version_no"),
        ForeignKeyConstraint(
            ["logical_material_id", "manager_id"],
            ["logical_materials.id", "logical_materials.manager_id"],
        ),
        ForeignKeyConstraint(
            ["document_id", "manager_id"], ["documents.id", "documents.manager_id"]
        ),
        ForeignKeyConstraint(
            ["supersedes_version_id", "manager_id", "logical_material_id"],
            ["material_versions.id", "material_versions.manager_id", "material_versions.logical_material_id"],
        ),
        CheckConstraint("version_no > 0", name="ck_material_version_positive"),
    )


class MaterialVersionState(Base):
    """Audited mutable validity and verification metadata for one version."""

    __tablename__ = "material_version_states"
    version_id = Column(String(36), primary_key=True)
    manager_id = Column(String(36), nullable=False, index=True)
    logical_material_id = Column(String(36), nullable=False, index=True)
    valid_from = Column(String(10), nullable=True)
    valid_until = Column(String(10), nullable=True)
    verification_status = Column(
        String(30), default="pending_verification", nullable=False
    )
    verified_by = Column(ForeignKey("users.id"), nullable=True)
    verified_at = Column(String(40), nullable=True)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["version_id", "manager_id", "logical_material_id"],
            ["material_versions.id", "material_versions.manager_id", "material_versions.logical_material_id"],
        ),
        CheckConstraint(
            "verification_status IN ('pending_verification', 'valid', 'expired', 'disabled')",
            name="ck_material_version_status",
        ),
    )


class MaterialScope(Base):
    """Reusable applicability link; linking never copies archived bytes."""

    __tablename__ = "material_scopes"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    logical_material_id = Column(String(36), nullable=False, index=True)
    scope_type = Column(String(20), nullable=False)
    scope_id = Column(String(100), nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=True)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["logical_material_id", "manager_id"],
            ["logical_materials.id", "logical_materials.manager_id"],
        ),
        UniqueConstraint("logical_material_id", "scope_type", "scope_id"),
        CheckConstraint(
            "scope_type IN ('manager', 'product', 'investor', 'account', 'business')",
            name="ck_material_scope_type",
        ),
    )


class MaterialBasket(Base):
    """One persistent, user-owned material basket per manager."""

    __tablename__ = "material_baskets"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    user_id = Column(ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("manager_id", "user_id"),
        UniqueConstraint("id", "manager_id"),
    )


class MaterialBasketItem(Base):
    """A frozen material version selected for later export."""

    __tablename__ = "material_basket_items"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    basket_id = Column(ForeignKey("material_baskets.id"), nullable=False, index=True)
    version_id = Column(ForeignKey("material_versions.id"), nullable=False, index=True)
    added_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        UniqueConstraint("basket_id", "version_id"),
    )


class MaterialExport(Base):
    """Immutable record and manifest for a generated material ZIP."""

    __tablename__ = "material_exports"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    user_id = Column(ForeignKey("users.id"), nullable=False, index=True)
    storage_key = Column(String(200), nullable=False)
    sha256 = Column(String(64), nullable=False)
    size = Column(Integer, nullable=False)
    manifest_json = Column(JSON, default=dict, nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (UniqueConstraint("id", "manager_id"),)


class CustodianInstitution(Base):
    """A manager-owned custodian/administrator used by opening templates."""

    __tablename__ = "custodian_institutions"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    code = Column(String(80), nullable=False)
    contact_name = Column(String(100), nullable=True)
    contact_email = Column(String(254), nullable=True)
    contact_phone = Column(String(50), nullable=True)
    notes = Column(Text, default="", nullable=False)
    active = Column(Boolean, default=True, nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    updated_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        UniqueConstraint("manager_id", "code"),
    )


class AccountOpeningTemplate(Base):
    """Versioned, intentionally simple checklist for one account type."""

    __tablename__ = "account_opening_templates"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    custodian_id = Column(String(36), nullable=False, index=True)
    account_type = Column(String(80), nullable=False)
    name = Column(String(200), nullable=False)
    version_no = Column(Integer, nullable=False)
    status = Column(String(20), default="active", nullable=False)
    effective_from = Column(String(10), nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        UniqueConstraint("custodian_id", "account_type", "version_no"),
        ForeignKeyConstraint(
            ["custodian_id", "manager_id"],
            ["custodian_institutions.id", "custodian_institutions.manager_id"],
        ),
        CheckConstraint("version_no > 0", name="ck_account_opening_template_version"),
        CheckConstraint(
            "status IN ('active', 'retired')", name="ck_account_opening_template_status"
        ),
    )


class AccountOpeningTemplateItem(Base):
    __tablename__ = "account_opening_template_items"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    template_id = Column(String(36), nullable=False, index=True)
    item_key = Column(String(80), nullable=False)
    label = Column(String(200), nullable=False)
    required = Column(Boolean, default=True, nullable=False)
    material_category = Column(String(40), nullable=True)
    material_type = Column(String(50), nullable=True)
    scope_type = Column(String(20), nullable=False)
    minimum_valid_days = Column(Integer, default=0, nullable=False)
    allowed_extensions = Column(JSON, default=list, nullable=False)
    copies = Column(Integer, default=1, nullable=False)
    output_filename = Column(String(255), nullable=False)
    directory_path = Column(String(500), default="", nullable=False)
    sort_order = Column(Integer, default=0, nullable=False)
    notes = Column(Text, default="", nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(
            ["template_id", "manager_id"],
            ["account_opening_templates.id", "account_opening_templates.manager_id"],
        ),
        UniqueConstraint("template_id", "item_key"),
        CheckConstraint(
            "scope_type IN ('manager', 'product', 'investor', 'account')",
            name="ck_account_opening_template_item_scope",
        ),
        CheckConstraint("minimum_valid_days >= 0", name="ck_account_opening_min_valid_days"),
        CheckConstraint("copies > 0 AND copies <= 20", name="ck_account_opening_copies"),
    )


class AccountOpeningBatch(Base):
    __tablename__ = "account_opening_batches"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    product_id = Column(String(36), nullable=False, index=True)
    custodian_id = Column(String(36), nullable=False, index=True)
    template_id = Column(String(36), nullable=False, index=True)
    investor_id = Column(String(36), nullable=True, index=True)
    account_id = Column(String(36), nullable=True, index=True)
    account_type = Column(String(80), nullable=False)
    status = Column(String(30), default="draft", nullable=False, index=True)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    updated_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        ForeignKeyConstraint(
            ["custodian_id", "manager_id"],
            ["custodian_institutions.id", "custodian_institutions.manager_id"],
        ),
        ForeignKeyConstraint(
            ["template_id", "manager_id"],
            ["account_opening_templates.id", "account_opening_templates.manager_id"],
        ),
        ForeignKeyConstraint(
            ["investor_id", "manager_id"], ["investors.id", "investors.manager_id"]
        ),
        ForeignKeyConstraint(
            ["account_id", "manager_id"],
            ["investor_bank_accounts.id", "investor_bank_accounts.manager_id"],
        ),
        CheckConstraint(
            "status IN ('draft', 'submitted', 'supplement_required', "
            "'supplement_submitted', 'completed', 'rejected')",
            name="ck_account_opening_batch_status",
        ),
    )


class AccountOpeningBatchItem(Base):
    __tablename__ = "account_opening_batch_items"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    batch_id = Column(String(36), nullable=False, index=True)
    template_item_id = Column(String(36), nullable=False)
    item_snapshot = Column(JSON, default=dict, nullable=False)
    suggested_version_id = Column(String(36), nullable=True)
    selected_version_id = Column(String(36), nullable=True)
    quality_status = Column(String(30), nullable=False)
    decision_status = Column(String(30), default="suggested", nullable=False)
    decision_note = Column(Text, default="", nullable=False)
    accepted_by = Column(ForeignKey("users.id"), nullable=True)
    accepted_at = Column(String(40), nullable=True)
    __table_args__ = (
        ForeignKeyConstraint(
            ["batch_id", "manager_id"],
            ["account_opening_batches.id", "account_opening_batches.manager_id"],
        ),
        ForeignKeyConstraint(
            ["template_item_id", "manager_id"],
            ["account_opening_template_items.id", "account_opening_template_items.manager_id"],
        ),
        ForeignKeyConstraint(["suggested_version_id"], ["material_versions.id"]),
        ForeignKeyConstraint(["selected_version_id"], ["material_versions.id"]),
        UniqueConstraint("batch_id", "template_item_id"),
        CheckConstraint(
            "quality_status IN ('ready', 'needs_confirmation', 'missing', 'expired')",
            name="ck_account_opening_item_quality",
        ),
        CheckConstraint(
            "decision_status IN ('suggested', 'accepted', 'replaced', 'missing', 'expired')",
            name="ck_account_opening_item_decision",
        ),
    )


class AccountOpeningPackage(Base):
    """Append-only package manifest, frozen to exact material versions."""

    __tablename__ = "account_opening_packages"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    batch_id = Column(String(36), nullable=False, index=True)
    round_no = Column(Integer, nullable=False)
    package_kind = Column(String(20), nullable=False)
    storage_key = Column(String(200), nullable=False)
    sha256 = Column(String(64), nullable=False)
    size = Column(Integer, nullable=False)
    manifest_json = Column(JSON, default=dict, nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        UniqueConstraint("batch_id", "round_no"),
        ForeignKeyConstraint(
            ["batch_id", "manager_id"],
            ["account_opening_batches.id", "account_opening_batches.manager_id"],
        ),
        CheckConstraint("round_no > 0", name="ck_account_opening_package_round"),
        CheckConstraint(
            "package_kind IN ('initial', 'supplement')",
            name="ck_account_opening_package_kind",
        ),
    )


class CustodianFeedback(Base):
    """Append-only external feedback and supplement request."""

    __tablename__ = "custodian_feedback"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    batch_id = Column(String(36), nullable=False, index=True)
    round_no = Column(Integer, nullable=False)
    feedback_type = Column(String(30), nullable=False)
    content = Column(Text, nullable=False)
    requested_item_ids = Column(JSON, default=list, nullable=False)
    source_document_id = Column(String(36), nullable=True)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["batch_id", "manager_id"],
            ["account_opening_batches.id", "account_opening_batches.manager_id"],
        ),
        ForeignKeyConstraint(
            ["source_document_id", "manager_id"],
            ["documents.id", "documents.manager_id"],
        ),
        CheckConstraint("round_no > 0", name="ck_custodian_feedback_round"),
        CheckConstraint(
            "feedback_type IN ('accepted', 'supplement_required', 'rejected', 'note')",
            name="ck_custodian_feedback_type",
        ),
    )


class ProductOperationRuleVersion(Base):
    """Append-versioned, deliberately small product operations rule card."""

    __tablename__ = "product_operation_rule_versions"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    product_id = Column(String(36), nullable=False, index=True)
    version_no = Column(Integer, nullable=False)
    status = Column(String(20), default="active", nullable=False)
    effective_from = Column(String(10), nullable=False)
    effective_to = Column(String(10), nullable=True)
    share_class_ids = Column(JSON, default=list, nullable=False)
    custodian_name = Column(String(200), nullable=True)
    registrar_name = Column(String(200), nullable=True)
    administrator_name = Column(String(200), nullable=True)
    closed_ended = Column(Boolean, default=False, nullable=False)
    closed_period_end = Column(String(10), nullable=True)
    subscription_rule = Column(JSON, default=dict, nullable=False)
    redemption_rule = Column(JSON, default=dict, nullable=False)
    subscription_confirm_offset = Column(Integer, default=0, nullable=False)
    subscription_confirm_basis = Column(String(20), default="trading_day", nullable=False)
    redemption_confirm_offset = Column(Integer, default=0, nullable=False)
    redemption_confirm_basis = Column(String(20), default="trading_day", nullable=False)
    redemption_payment_offset = Column(Integer, default=0, nullable=False)
    redemption_payment_basis = Column(String(20), default="trading_day", nullable=False)
    nav_frequency = Column(String(30), default="daily", nullable=False)
    disclosure_frequency = Column(String(30), default="quarterly", nullable=False)
    disclosure_months = Column(JSON, default=list, nullable=False)
    disclosure_day = Column(Integer, nullable=True)
    term_end = Column(String(10), nullable=True)
    source_document_id = Column(String(36), nullable=True)
    source_page = Column(String(50), nullable=True)
    source_note = Column(Text, default="", nullable=False)
    confirmed_by = Column(ForeignKey("users.id"), nullable=False)
    confirmed_at = Column(String(40), default=now, nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        UniqueConstraint("product_id", "version_no"),
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        ForeignKeyConstraint(
            ["source_document_id", "manager_id"],
            ["documents.id", "documents.manager_id"],
        ),
        CheckConstraint("version_no > 0", name="ck_product_operation_rule_version"),
        CheckConstraint(
            "status IN ('active', 'superseded')", name="ck_product_operation_rule_status"
        ),
        CheckConstraint(
            "subscription_confirm_basis IN ('calendar_day', 'trading_day')",
            name="ck_subscription_confirm_basis",
        ),
        CheckConstraint(
            "redemption_confirm_basis IN ('calendar_day', 'trading_day')",
            name="ck_redemption_confirm_basis",
        ),
        CheckConstraint(
            "redemption_payment_basis IN ('calendar_day', 'trading_day')",
            name="ck_redemption_payment_basis",
        ),
        CheckConstraint(
            "subscription_confirm_offset >= 0 AND redemption_confirm_offset >= 0 "
            "AND redemption_payment_offset >= 0",
            name="ck_product_operation_offsets",
        ),
        CheckConstraint(
            "disclosure_day IS NULL OR (disclosure_day >= 1 AND disclosure_day <= 31)",
            name="ck_product_operation_disclosure_day",
        ),
    )


class ProductOperationException(Base):
    """One-off opening/closure which never rewrites the underlying rule version."""

    __tablename__ = "product_operation_exceptions"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    product_id = Column(String(36), nullable=False, index=True)
    event_date = Column(String(10), nullable=False, index=True)
    business_type = Column(String(20), nullable=False)
    action = Column(String(20), nullable=False)
    cutoff = Column(String(5), nullable=True)
    note = Column(Text, nullable=False)
    source_document_id = Column(String(36), nullable=True)
    status = Column(String(20), default="active", nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        ForeignKeyConstraint(
            ["source_document_id", "manager_id"],
            ["documents.id", "documents.manager_id"],
        ),
        CheckConstraint(
            "business_type IN ('subscription', 'redemption', 'both')",
            name="ck_product_operation_exception_business_type",
        ),
        CheckConstraint(
            "action IN ('open', 'close')", name="ck_product_operation_exception_action"
        ),
        CheckConstraint(
            "status IN ('active', 'cancelled')", name="ck_product_operation_exception_status"
        ),
    )


class OperationWorkItem(Base):
    """Persistent daily item tied to the rule version that calculated it."""

    __tablename__ = "operation_work_items"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    product_id = Column(String(36), nullable=True, index=True)
    rule_version_id = Column(String(36), nullable=True, index=True)
    exception_id = Column(String(36), nullable=True)
    kind = Column(String(40), nullable=False, index=True)
    business_date = Column(String(10), nullable=True)
    due_at = Column(String(40), nullable=True, index=True)
    title = Column(String(300), nullable=False)
    status = Column(String(20), default="open", nullable=False, index=True)
    waiting_on = Column(String(20), nullable=True, index=True)
    uncertain = Column(Boolean, default=False, nullable=False)
    uncertainty_reason = Column(Text, default="", nullable=False)
    target_type = Column(String(30), default="product", nullable=False)
    target_id = Column(String(36), nullable=True)
    details = Column(JSON, default=dict, nullable=False)
    dedup_key = Column(String(300), nullable=False)
    completed_by = Column(ForeignKey("users.id"), nullable=True)
    completed_at = Column(String(40), nullable=True)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("manager_id", "dedup_key"),
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        ForeignKeyConstraint(
            ["rule_version_id", "manager_id"],
            ["product_operation_rule_versions.id", "product_operation_rule_versions.manager_id"],
        ),
        ForeignKeyConstraint(["exception_id"], ["product_operation_exceptions.id"]),
        CheckConstraint(
            "status IN ('open', 'waiting', 'completed', 'cancelled')",
            name="ck_operation_work_item_status",
        ),
        CheckConstraint(
            "waiting_on IS NULL OR waiting_on IN ('custodian', 'registrar', 'investor')",
            name="ck_operation_work_item_waiting_on",
        ),
        CheckConstraint(
            "target_type IN ('product', 'business', 'mail', 'material', 'opening_batch')",
            name="ck_operation_work_item_target_type",
        ),
    )


class ValuationSnapshot(Base):
    __tablename__ = "valuation_snapshots"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False)
    product_id = Column(String(36), nullable=False)
    valuation_date = Column(String(10), nullable=False)
    fingerprint = Column(String(64), nullable=False)
    document_id = Column(String(36), nullable=False)
    parser_version = Column(String(40), nullable=False)
    payload = Column(JSON, nullable=False)
    valid = Column(Boolean, nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["product_id", "manager_id"], ["products.id", "products.manager_id"]),
        ForeignKeyConstraint(["document_id", "manager_id"], ["documents.id", "documents.manager_id"]),
        UniqueConstraint("id", "manager_id"),
        UniqueConstraint("id", "manager_id", "product_id", "valuation_date"),
        UniqueConstraint("product_id", "valuation_date", "fingerprint"),
        Index("ix_valuation_product_date", "product_id", "valuation_date"),
    )


class ValuationImport(Base):
    __tablename__ = "valuation_imports"
    document_id = Column(String(36), primary_key=True)
    manager_id = Column(ForeignKey("managers.id"), nullable=False)
    snapshot_id = Column(String(36), nullable=True)
    status = Column(String(20), default="queued", nullable=False)
    error = Column(String(500), nullable=True)
    updated_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["document_id", "manager_id"], ["documents.id", "documents.manager_id"]),
        ForeignKeyConstraint(["snapshot_id", "manager_id"], ["valuation_snapshots.id", "valuation_snapshots.manager_id"]),
        CheckConstraint("status IN ('queued', 'succeeded', 'needs_review')", name="ck_valuation_import_status"),
        Index("ix_valuation_import_due", "status", "updated_at"),
    )


class ValuationSelection(Base):
    __tablename__ = "valuation_selections"
    product_id = Column(String(36), primary_key=True)
    valuation_date = Column(String(10), primary_key=True)
    manager_id = Column(ForeignKey("managers.id"), nullable=False)
    snapshot_id = Column(String(36), nullable=True)
    status = Column(String(20), default="ready", nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["product_id", "manager_id"], ["products.id", "products.manager_id"]),
        ForeignKeyConstraint(["snapshot_id", "manager_id", "product_id", "valuation_date"],
                             ["valuation_snapshots.id", "valuation_snapshots.manager_id", "valuation_snapshots.product_id", "valuation_snapshots.valuation_date"]),
        CheckConstraint("status IN ('ready', 'conflict', 'needs_review')", name="ck_valuation_selection_status"),
    )


class ParseJob(Base):
    __tablename__ = "parse_jobs"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False)
    document_id = Column(String(36), nullable=False, unique=True)
    status = Column(String(20), default="queued", nullable=False)
    result = Column(JSON, default=dict, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_id", "manager_id"], ["documents.id", "documents.manager_id"]
        ),
    )


class NavRecord(Base):
    __tablename__ = "nav_records"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    product_id = Column(String(36), nullable=False)
    share_id = Column(String(36), nullable=False)
    valuation_date = Column(String(10), nullable=False)
    unit_nav = Column(Numeric(24, 10), nullable=False)
    accumulated_nav = Column(Numeric(24, 10), nullable=True)
    net_assets = Column(Numeric(30, 4), nullable=True)
    total_shares = Column(Numeric(30, 4), nullable=True)
    source = Column(String(30), nullable=False)
    document_id = Column(String(36), nullable=True)
    actor_id = Column(ForeignKey("users.id"), nullable=True)
    received_at = Column(String(40), default=now, nullable=False)
    row_key = Column(String(100), nullable=True)
    reported_metrics = Column(JSON, default=dict, nullable=False)
    validation = Column(JSON, default=list, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["share_id", "manager_id", "product_id"],
            [
                "share_classes.id",
                "share_classes.manager_id",
                "share_classes.product_id",
            ],
        ),
        ForeignKeyConstraint(
            ["document_id", "manager_id"], ["documents.id", "documents.manager_id"]
        ),
        UniqueConstraint("id", "manager_id", "share_id", "valuation_date"),
        UniqueConstraint("document_id", "row_key"),
    )


class NavSource(Base):
    """Append-only field evidence; the values are what this document actually disclosed."""
    __tablename__ = "nav_sources"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False)
    share_id = Column(String(36), nullable=False)
    valuation_date = Column(String(10), nullable=False)
    record_id = Column(String(36), nullable=False, index=True)
    document_id = Column(String(36), nullable=False)
    row_key = Column(String(100), nullable=False)
    values = Column(JSON, nullable=False)
    parser_version = Column(String(80), nullable=True)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["record_id", "manager_id", "share_id", "valuation_date"],
            ["nav_records.id", "nav_records.manager_id", "nav_records.share_id", "nav_records.valuation_date"],
        ),
        ForeignKeyConstraint(["document_id", "manager_id"], ["documents.id", "documents.manager_id"]),
        UniqueConstraint("record_id", "document_id", "row_key"),
    )


class EffectiveNav(Base):
    __tablename__ = "effective_nav"
    manager_id = Column(ForeignKey("managers.id"), nullable=False)
    share_id = Column(ForeignKey("share_classes.id"), primary_key=True)
    valuation_date = Column(String(10), primary_key=True)
    record_id = Column(String(36), nullable=False)
    reversal = Column(Boolean, default=False, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["record_id", "manager_id", "share_id", "valuation_date"],
            [
                "nav_records.id",
                "nav_records.manager_id",
                "nav_records.share_id",
                "nav_records.valuation_date",
            ],
        ),
    )


class ExceptionTask(Base):
    __tablename__ = "exception_tasks"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    product_id = Column(String(36), nullable=True)
    share_id = Column(ForeignKey("share_classes.id"), nullable=True)
    valuation_date = Column(String(10), nullable=True)
    kind = Column(String(30), nullable=False)
    dedup_key = Column(String(250), nullable=False)
    status = Column(String(20), default="open", nullable=False)
    assignee_id = Column(ForeignKey("users.id"), nullable=True)
    payload = Column(JSON, default=dict, nullable=False)
    resolution = Column(JSON, nullable=True)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("manager_id", "dedup_key"),
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
    )


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    actor_id = Column(ForeignKey("users.id"), nullable=True)
    action = Column(String(80), nullable=False)
    object_id = Column(String(36), nullable=False)
    details = Column(JSON, default=dict, nullable=False)
    created_at = Column(String(40), default=now, nullable=False)


class Mailbox(Base):
    __tablename__ = "mailboxes"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False)
    label = Column(String(100), nullable=False)
    env_prefix = Column(String(80), nullable=False, unique=True)
    host = Column(String(253), default="", nullable=False)
    port = Column(Integer, default=993, nullable=False)
    tls = Column(String(10), default="ssl", nullable=False)
    username = Column(String(254), default="", nullable=False)
    credential_ciphertext = Column(Text, nullable=True)
    all_folders = Column(Boolean, default=False, nullable=False)
    send_id = Column(Boolean, default=False, nullable=False)
    since = Column(String(10), nullable=False)
    enabled = Column(Boolean, default=False, nullable=False)
    last_sync = Column(String(40), nullable=True)
    error = Column(String(200), nullable=True)


class MailReceipt(Base):
    __tablename__ = "mail_receipts"
    id = Column(String(36), primary_key=True, default=uid)
    mailbox_id = Column(ForeignKey("mailboxes.id"), nullable=False)
    folder = Column(String(255), default="INBOX", nullable=False)
    uid_validity = Column(String(40), nullable=False)
    message_uid = Column(String(40), nullable=False)
    document_id = Column(ForeignKey("documents.id"), nullable=False)
    __table_args__ = (
        UniqueConstraint("mailbox_id", "folder", "uid_validity", "message_uid"),
    )


class MailItem(Base):
    __tablename__ = "mail_items"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    document_id = Column(String(36), nullable=False, unique=True)
    category = Column(String(40), nullable=False)
    title = Column(String(500), nullable=False)
    sender = Column(String(500), default="", nullable=False)
    business_date = Column(String(10), nullable=True)
    handling_mode = Column(String(20), nullable=False)
    priority = Column(String(20), default="normal", nullable=False)
    classification_source = Column(String(20), default="rule", nullable=False)
    confidence = Column(Integer, default=0, nullable=False)
    status = Column(String(20), default="received", nullable=False)
    excerpt = Column(Text, default="", nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(
            ["document_id", "manager_id"], ["documents.id", "documents.manager_id"]
        ),
    )


class MailItemProduct(Base):
    __tablename__ = "mail_item_products"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False)
    mail_item_id = Column(String(36), nullable=False)
    product_id = Column(String(36), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["mail_item_id", "manager_id"], ["mail_items.id", "mail_items.manager_id"]
        ),
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        UniqueConstraint("mail_item_id", "product_id"),
    )


class MailAttachmentRoute(Base):
    """Current attachment-level routing state; originals remain in Document."""

    __tablename__ = "mail_attachment_routes"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    mail_item_id = Column(String(36), nullable=False, index=True)
    document_id = Column(String(36), nullable=False, index=True)
    category = Column(String(50), nullable=False, index=True)
    classification_source = Column(String(20), default="rule", nullable=False)
    confidence_level = Column(String(20), default="low", nullable=False)
    status = Column(String(20), default="pending", nullable=False, index=True)
    duplicate_of_document_id = Column(String(36), nullable=True)
    confirmed_business_matter_id = Column(String(36), nullable=True, index=True)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(
            ["mail_item_id", "manager_id"], ["mail_items.id", "mail_items.manager_id"]
        ),
        ForeignKeyConstraint(
            ["document_id", "manager_id"], ["documents.id", "documents.manager_id"]
        ),
        ForeignKeyConstraint(
            ["duplicate_of_document_id", "manager_id"], ["documents.id", "documents.manager_id"]
        ),
        ForeignKeyConstraint(
            ["confirmed_business_matter_id", "manager_id"],
            ["business_matters.id", "business_matters.manager_id"],
        ),
        UniqueConstraint("document_id", "manager_id"),
        CheckConstraint(
            "category IN ('subscription_redemption_confirmation', "
            "'account_opening_feedback', 'contract', 'nav', 'ordinary_notice', 'pending')",
            name="ck_mail_attachment_route_category",
        ),
        CheckConstraint(
            "confidence_level IN ('high', 'medium', 'low')",
            name="ck_mail_attachment_route_confidence",
        ),
        CheckConstraint(
            "status IN ('pending', 'suggested', 'confirmed', 'dismissed')",
            name="ck_mail_attachment_route_status",
        ),
    )


class MailAttachmentCandidate(Base):
    __tablename__ = "mail_attachment_candidates"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    route_id = Column(String(36), nullable=False, index=True)
    business_matter_id = Column(String(36), nullable=False, index=True)
    score = Column(Integer, nullable=False)
    confidence_level = Column(String(20), nullable=False)
    reasons = Column(JSON, default=list, nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["route_id", "manager_id"],
            ["mail_attachment_routes.id", "mail_attachment_routes.manager_id"],
        ),
        ForeignKeyConstraint(
            ["business_matter_id", "manager_id"],
            ["business_matters.id", "business_matters.manager_id"],
        ),
        UniqueConstraint("route_id", "business_matter_id"),
        CheckConstraint("score >= 0 AND score <= 100", name="ck_mail_attachment_candidate_score"),
    )


class MailAttachmentDecision(Base):
    """Append-only human decision and correction history."""

    __tablename__ = "mail_attachment_decisions"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    route_id = Column(String(36), nullable=False, index=True)
    decision = Column(String(30), nullable=False)
    business_matter_id = Column(String(36), nullable=True)
    actor_id = Column(ForeignKey("users.id"), nullable=False)
    reason = Column(Text, default="", nullable=False)
    details = Column(JSON, default=dict, nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["route_id", "manager_id"],
            ["mail_attachment_routes.id", "mail_attachment_routes.manager_id"],
        ),
        ForeignKeyConstraint(
            ["business_matter_id", "manager_id"],
            ["business_matters.id", "business_matters.manager_id"],
        ),
        CheckConstraint(
            "decision IN ('confirmed', 'corrected', 'unlinked', 'classification_corrected', 'dismissed', 'reopened')",
            name="ck_mail_attachment_decision_type",
        ),
    )


class MailMatchRule(Base):
    """Small, explainable rules saved from a human routing decision."""

    __tablename__ = "mail_match_rules"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    sender_domain = Column(String(253), nullable=True)
    subject_token = Column(String(100), nullable=True)
    filename_token = Column(String(100), nullable=True)
    product_id = Column(String(36), nullable=True)
    business_type = Column(String(30), nullable=True)
    category = Column(String(50), nullable=True)
    created_from_decision_id = Column(ForeignKey("mail_attachment_decisions.id"), nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    active = Column(Boolean, default=True, nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        CheckConstraint(
            "business_type IS NULL OR business_type IN ('subscription', 'purchase', 'redemption')",
            name="ck_mail_match_rule_business_type",
        ),
    )


class MailAction(Base):
    __tablename__ = "mail_actions"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    mail_item_id = Column(String(36), nullable=False, unique=True)
    suggested_action = Column(String(500), nullable=False)
    due_at = Column(String(40), nullable=True)
    status = Column(String(20), default="open", nullable=False)
    assignee_id = Column(ForeignKey("users.id"), nullable=True)
    result = Column(JSON, nullable=True)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["mail_item_id", "manager_id"], ["mail_items.id", "mail_items.manager_id"]
        ),
    )


Index(
    "ix_nav_lookup", NavRecord.manager_id, NavRecord.share_id, NavRecord.valuation_date
)


class ReceiptPolicy(Base):
    __tablename__ = "receipt_policies"
    manager_id = Column(ForeignKey("managers.id"), primary_key=True)
    enabled = Column(Boolean, default=False, nullable=False)
    start_date = Column(String(10), nullable=False)
    followup_time = Column(String(5), default="09:00", nullable=False)
    last_scheduled_date = Column(String(10), nullable=True)
    last_checked_at = Column(String(40), nullable=True)
    error = Column(String(250), nullable=True)


class ReceiptExpectation(Base):
    __tablename__ = "receipt_expectations"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False)
    product_id = Column(String(36), nullable=False)
    share_id = Column(String(36), nullable=False)
    valuation_date = Column(String(10), nullable=False)
    due_date = Column(String(10), nullable=False)
    cutoff = Column(String(5), nullable=False)
    followup_date = Column(String(10), nullable=True)
    followup_time = Column(String(5), nullable=False)
    calendar_version = Column(String(40), nullable=False)
    received_at = Column(String(40), nullable=True)
    document_id = Column(String(36), nullable=True)
    record_id = Column(String(36), nullable=True)
    cancelled = Column(Boolean, default=False, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["share_id", "manager_id", "product_id"],
                             ["share_classes.id", "share_classes.manager_id", "share_classes.product_id"]),
        ForeignKeyConstraint(["document_id", "manager_id"], ["documents.id", "documents.manager_id"]),
        ForeignKeyConstraint(["record_id", "manager_id", "share_id", "valuation_date"],
                             ["nav_records.id", "nav_records.manager_id", "nav_records.share_id", "nav_records.valuation_date"]),
        UniqueConstraint("share_id", "valuation_date"),
        Index("ix_receipt_pending", "manager_id", "cancelled", "received_at"),
    )


class OpeningFolder(Base):
    """Editable selection of originals; no classification or template required."""
    __tablename__ = "opening_folders"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False, index=True)
    product_id = Column(String(36), nullable=False)
    title = Column(String(200), nullable=False)
    notes = Column(Text, default="", nullable=False)
    document_ids = Column(JSON, default=list, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(["product_id", "manager_id"], ["products.id", "products.manager_id"]),
    )


class OpeningFolderExport(Base):
    """Immutable ZIP snapshot, independent of later file selection changes."""
    __tablename__ = "opening_folder_exports"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False)
    folder_id = Column(String(36), nullable=False, index=True)
    folder_revision = Column(Integer, nullable=False)
    filename = Column(String(240), nullable=False)
    storage_key = Column(String(240), nullable=False)
    sha256 = Column(String(64), nullable=False)
    size = Column(Integer, nullable=False)
    manifest_json = Column(JSON, nullable=False)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["folder_id", "manager_id"], ["opening_folders.id", "opening_folders.manager_id"]),
    )


class PositionChange(Base):
    """Evidence follow-up; never an additive holding fact."""
    __tablename__ = "position_changes"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    investor_id = Column(String(36), nullable=False)
    product_id = Column(String(36), nullable=False, index=True)
    share_id = Column(String(36), nullable=True)
    before_snapshot_id = Column(String(36), nullable=False)
    after_snapshot_id = Column(String(36), nullable=True, unique=True)
    missing_key = Column(String(36), nullable=True, unique=True)
    missing_document_id = Column(String(36), nullable=True)
    missing_as_of_date = Column(String(10), nullable=True)
    status = Column(String(30), default="needs_document", nullable=False)
    business_type = Column(String(30), nullable=True)
    confirmation_date = Column(String(10), nullable=True)
    transaction_details = Column(JSON, default=dict, nullable=False)
    notes = Column(Text, default="", nullable=False)
    review_reason = Column(String(100), nullable=True)
    missing_reason = Column(String(30), nullable=True)
    completed_by = Column(ForeignKey("users.id"), nullable=True)
    completed_at = Column(String(40), nullable=True)
    created_at = Column(String(40), default=now, nullable=False)
    updated_at = Column(String(40), default=now, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("id", "manager_id"),
        ForeignKeyConstraint(["investor_id", "manager_id"], ["investors.id", "investors.manager_id"]),
        ForeignKeyConstraint(["product_id", "manager_id"], ["products.id", "products.manager_id"]),
        ForeignKeyConstraint(["share_id", "manager_id", "product_id"], ["share_classes.id", "share_classes.manager_id", "share_classes.product_id"]),
        ForeignKeyConstraint(["before_snapshot_id", "manager_id"], ["investor_position_snapshots.id", "investor_position_snapshots.manager_id"]),
        ForeignKeyConstraint(["after_snapshot_id", "manager_id"], ["investor_position_snapshots.id", "investor_position_snapshots.manager_id"]),
        ForeignKeyConstraint(["missing_document_id", "manager_id"], ["documents.id", "documents.manager_id"]),
        CheckConstraint("(after_snapshot_id IS NOT NULL AND missing_key IS NULL AND missing_document_id IS NULL AND missing_as_of_date IS NULL) OR (after_snapshot_id IS NULL AND missing_key = before_snapshot_id AND missing_key IS NOT NULL AND missing_document_id IS NOT NULL AND missing_as_of_date IS NOT NULL)", name="ck_position_change_evidence"),
        CheckConstraint("status IN ('needs_document','needs_review','completed')", name="ck_position_change_status"),
    )


class PositionChangeDocument(Base):
    __tablename__ = "position_change_documents"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False)
    change_id = Column(String(36), nullable=False, index=True)
    document_id = Column(String(36), nullable=False)
    method = Column(String(20), nullable=False)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["change_id", "manager_id"], ["position_changes.id", "position_changes.manager_id"]),
        ForeignKeyConstraint(["document_id", "manager_id"], ["documents.id", "documents.manager_id"]),
        UniqueConstraint("change_id", "document_id"),
    )


class PositionChangeMatter(Base):
    __tablename__ = "position_change_matters"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(String(36), nullable=False)
    change_id = Column(String(36), nullable=False, index=True)
    matter_id = Column(String(36), nullable=False)
    rejected = Column(Boolean, default=False, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["change_id", "manager_id"], ["position_changes.id", "position_changes.manager_id"]),
        ForeignKeyConstraint(["matter_id", "manager_id"], ["business_matters.id", "business_matters.manager_id"]),
        UniqueConstraint("change_id", "matter_id"),
    )


class PositionConfirmation(Base):
    """Bounded extraction cache; original documents remain immutable."""
    __tablename__ = "position_confirmations"
    document_id = Column(String(36), primary_key=True)
    manager_id = Column(String(36), nullable=False, index=True)
    records = Column(JSON, default=list, nullable=False)
    error = Column(String(100), nullable=True)
    created_at = Column(String(40), default=now, nullable=False)
    __table_args__ = (ForeignKeyConstraint(["document_id", "manager_id"], ["documents.id", "documents.manager_id"]),)


class PositionChangeWatch(Base):
    __tablename__ = "position_change_watches"
    manager_id = Column(ForeignKey("managers.id"), primary_key=True)
    started_at = Column(String(40), default=now, nullable=False)


class ArchiveExtractionJob(Base):
    __tablename__ = "archive_extraction_jobs"
    id = Column(String(36), primary_key=True, default=uid)
    manager_id = Column(ForeignKey("managers.id"), nullable=False, index=True)
    document_id = Column(String(36), nullable=False, unique=True)
    status = Column(String(20), nullable=False, default="queued")
    results = Column(JSON, nullable=False, default=dict)
    error = Column(String(500), nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    password_ciphertext = Column(Text, nullable=True)
    revision = Column(Integer, nullable=False, default=1)
    created_at = Column(String(40), nullable=False, default=now)
    updated_at = Column(String(40), nullable=False, default=now)
    __table_args__ = (
        ForeignKeyConstraint(["document_id", "manager_id"], ["documents.id", "documents.manager_id"]),
        CheckConstraint("status IN ('queued', 'succeeded', 'needs_review')", name="archive_extraction_status"),
        Index("ix_archive_extraction_due", "status", "created_at", "id"),
    )
