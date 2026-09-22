from sqlalchemy import (
    JSON,
    Boolean,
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
