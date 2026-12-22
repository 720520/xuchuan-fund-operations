import re
from datetime import date, datetime
from urllib.parse import urlsplit
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Login(Strict):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)

    model_config = ConfigDict(extra="forbid")  # Password spaces are significant.


class ProductCreate(Strict):
    code: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    currency: str = Field(default="CNY", pattern=r"^[A-Z]{3}$")
    strategy: str = Field(default="", max_length=80)
    shares: list[str] = Field(min_length=1, max_length=30)

    @field_validator("shares")
    @classmethod
    def clean_shares(cls, value):
        value = [s.strip() for s in value]
        if any(not s or len(s) > 80 for s in value) or len(set(value)) != len(value):
            raise ValueError("份额名称不能为空、重复或超过 80 字")
        return value


class ProductCandidateCreate(ProductCreate):
    @model_validator(mode='before')
    @classmethod
    def normalize_suggested_shares(cls, data):
        from .candidate_shares import candidate_share_names
        if isinstance(data, dict) and isinstance(data.get('name'), str) and isinstance(data.get('shares'), list) and all(
                isinstance(name, str) for name in data['shares']):
            return {**data, 'shares': candidate_share_names(data['shares'], data.get('name'))}
        return data

    expected: bool = True
    frequency: Literal['daily', 'weekly', 'off'] = 'daily'
    weekday: int = Field(default=4, ge=0, le=6)
    cutoff: str = Field(default='15:00', pattern=r'^(?:[01]\d|2[0-3]):[0-5]\d$')


class Schedule(Strict):
    expected: bool
    frequency: Literal["daily", "weekly", "off"]
    weekday: int = Field(default=4, ge=0, le=6)
    cutoff: str = Field(default="15:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")


class ProductInformation(Strict):
    revision: int = Field(ge=1)
    established_on: date | None
    filing_code: str | None = Field(max_length=80)
    product_notes: str | None = Field(max_length=5000)
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("filing_code", "product_notes", mode="before")
    @classmethod
    def empty_as_null(cls, value):
        return value.strip() or None if isinstance(value, str) else value


class ProductOperations(Strict):
    revision: int = Field(ge=1)
    custodian_name: str | None = Field(default=None, max_length=100)
    custodian_url: str | None = Field(default=None, max_length=1000)
    next_open_date: date | None = None
    opening_kind: Literal["subscription", "redemption", "both"] | None = None
    materials_due_at: datetime | None = None
    opening_note: str | None = Field(default=None, max_length=2000)
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("custodian_name", "custodian_url", "opening_note", mode="before")
    @classmethod
    def empty_as_null(cls, value):
        return value.strip() or None if isinstance(value, str) else value

    @field_validator("custodian_url")
    @classmethod
    def safe_platform_url(cls, value):
        if value is not None:
            parsed = urlsplit(value)
            if (parsed.scheme != "https" or not parsed.hostname
                    or parsed.username or parsed.password
                    or any(c.isspace() for c in value) or "\\" in value):
                raise ValueError("托管平台地址必须为不含账号密码的 HTTPS 地址")
        return value

    @model_validator(mode="after")
    def consistent_schedule(self):
        if self.custodian_url and not self.custodian_name:
            raise ValueError("请填写托管平台名称")
        if bool(self.next_open_date) != bool(self.opening_kind):
            raise ValueError("开放日期与开放类型需同时填写或清空")
        if self.materials_due_at:
            if self.materials_due_at.tzinfo is not None:
                raise ValueError("材料截止时间请使用北京时间，不带时区偏移")
            if not self.next_open_date or self.materials_due_at.date() > self.next_open_date:
                raise ValueError("材料截止时间不能晚于开放日期")
        return self


class ShareCreate(Strict):
    name: str = Field(min_length=1, max_length=80)


class NavInput(Strict):
    product_id: str
    share_id: str
    valuation_date: date
    unit_nav: str = Field(min_length=1, max_length=60)
    accumulated_nav: str | None = Field(default=None, max_length=60)
    net_assets: str | None = Field(default=None, max_length=60)
    total_shares: str | None = Field(default=None, max_length=60)


class Revision(Strict):
    revision: int = Field(ge=1)


class Resolution(Revision):
    record_id: str
    reversal: bool = False
    reason: str = Field(default="", max_length=2000)


class Assign(Revision):
    user_id: str | None = None
    reason: str = Field(min_length=1, max_length=2000)


class ManualCompletion(Revision):
    reason: str = Field(min_length=1, max_length=2000)
    complete_material: Literal[True]
    records: list[NavInput] = Field(min_length=1, max_length=100)


class Access(Strict):
    roles: list[str] = Field(max_length=10)
    can_download: bool = False
    product_ids: list[str] = Field(default_factory=list, max_length=500)


class UserCreate(Access):
    email: str = Field(min_length=3, max_length=254)
    name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=12, max_length=128)
    model_config = ConfigDict(extra="forbid")


class PasswordChange(Strict):
    old_password: str = Field(max_length=128)
    new_password: str = Field(min_length=12, max_length=128)
    model_config = ConfigDict(extra="forbid")


class MailboxCreate(Strict):
    label: str = Field(min_length=1, max_length=100)
    host: str = Field(min_length=1, max_length=253, pattern=r"^[A-Za-z0-9.-]+$")
    port: int = Field(ge=1, le=65535)
    tls: Literal["ssl", "starttls"]
    username: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=512)
    since: date
    all_folders: bool = True
    send_id: bool = False
    enabled: bool = True

    model_config = ConfigDict(
        extra="forbid"
    )  # Authorization-code spaces are significant.

    @field_validator("label", "host", "username")
    @classmethod
    def clean_mailbox_text(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("邮箱名称、服务器和账号不能为空")
        return value


class MailboxUpdate(Strict):
    label: str = Field(min_length=1, max_length=100)
    host: str = Field(min_length=1, max_length=253, pattern=r"^[A-Za-z0-9.-]+$")
    port: int = Field(ge=1, le=65535)
    tls: Literal["ssl", "starttls"]
    username: str = Field(min_length=1, max_length=254)
    password: str | None = Field(default=None, min_length=1, max_length=512)
    since: date
    all_folders: bool = True
    send_id: bool = False
    enabled: bool = True

    model_config = ConfigDict(
        extra="forbid"
    )  # Authorization-code spaces are significant.

    @field_validator("label", "host", "username")
    @classmethod
    def clean_mailbox_text(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("邮箱名称、服务器和账号不能为空")
        return value


class MailActionCompletion(Revision):
    reason: str = Field(default="", max_length=2000)


class MailClassification(Revision):
    category: Literal[
        "nav_valuation",
        "virtual_nav",
        "futures_settlement",
        "reconciliation_data",
        "risk_monitoring",
        "open_day_calendar",
        "contract_seal",
        "investor_redemption",
        "security",
        "action_required",
        "completion_receipt",
        "marketing",
        "other",
    ]
    handling_mode: Literal["task", "receipt", "archive"]
    suggested_action: str | None = Field(default=None, max_length=500)


class ExceptionMailDisposition(Revision):
    disposition: Literal["notification", "duplicate", "void"]
    reason: str = Field(min_length=1, max_length=2000)


class RuleInput(Strict):
    max_nav_change: str | None = Field(default=None, max_length=20)


class ReceiptPolicyInput(Strict):
    enabled: bool
    start_date: date
    followup_time: str = Field(default="09:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    calendar_confirmed: Literal[True]


class ReceiptFollowup(Revision):
    reason: str = Field(min_length=1, max_length=2000)


class MaterialReceived(ReceiptFollowup):
    document_id: str


class MaterialOrganization(Strict):
    revision: int = Field(default=0, ge=0)
    logical_revision: int = Field(default=0, ge=0)
    version_revision: int = Field(default=0, ge=0)
    canonical_name: str | None = Field(default=None, max_length=500)
    category: Literal[
        "nav_valuation",
        "contract",
        "investor_qualification",
        "subscription_redemption",
        "filing",
        "custody_account",
        "periodic_report",
        "risk_compliance",
        "operation_evidence",
        "other",
    ]
    material_type: Literal[
        "qualified_investor_commitment",
        "risk_questionnaire",
        "investor_information_form",
        "identity_front",
        "identity_back",
        "identity_document",
        "asset_proof",
        "tax_declaration",
        "professional_investor_proof",
        "institution_certificate",
        "representative_identity",
        "authorization",
        "product_filing_certificate",
        "bank_account_proof",
        "special_object_confirmation",
        "contract",
        "risk_disclosure",
        "supplemental_agreement",
        "subscription_form",
        "redemption_form",
        "share_confirmation",
        "position_statement",
        "dividend_notice",
        "double_recording",
        "cooling_off_callback",
        "transfer_voucher",
        "custom",
    ] | None = None
    title: str | None = Field(default=None, max_length=500)
    business_date: date | None = None
    period_start: date | None = None
    period_end: date | None = None
    product_ids: list[str] = Field(default_factory=list, max_length=500)
    investor_ids: list[str] = Field(default_factory=list, max_length=500)
    account_ids: list[str] = Field(default_factory=list, max_length=500)
    business_ids: list[str] = Field(default_factory=list, max_length=500)
    manager_scope: bool = False
    valid_from: date | None = None
    valid_until: date | None = None
    verification_status: Literal[
        "pending_verification", "valid", "expired", "disabled"
    ] = "pending_verification"
    sensitivity: Literal["standard", "investor_sensitive"] = "standard"
    notes: str = Field(default="", max_length=2000)
    confirmed: Literal[True]

    @field_validator("product_ids", "investor_ids", "account_ids", "business_ids")
    @classmethod
    def unique_scope_ids(cls, value):
        if any(not item for item in value) or len(set(value)) != len(value):
            raise ValueError("适用范围标识不能为空或重复")
        return value

    @model_validator(mode="after")
    def valid_period(self):
        if self.period_end and not self.period_start:
            raise ValueError("填写期间结束日时必须填写开始日")
        if self.period_start and self.period_end and self.period_end < self.period_start:
            raise ValueError("资料期间结束日不能早于开始日")
        if self.valid_from and self.valid_until and self.valid_until < self.valid_from:
            raise ValueError("资料有效期结束日不能早于开始日")
        return self


class MaterialVersionStateUpdate(Strict):
    revision: int = Field(ge=1)
    valid_from: date | None = None
    valid_until: date | None = None
    verification_status: Literal[
        "pending_verification", "valid", "expired", "disabled"
    ]
    reason: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def valid_dates(self):
        if self.valid_from and self.valid_until and self.valid_until < self.valid_from:
            raise ValueError("资料有效期结束日不能早于开始日")
        return self


class InvestorSave(Strict):
    revision: int = Field(default=0, ge=0)
    investor_type: Literal[
        "individual",
        "institution",
        "fund_product",
        "asset_management",
        "manager_co_investment",
        "other",
    ]
    display_name: str = Field(min_length=1, max_length=200)
    suitability_class: Literal["ordinary", "professional", "unknown"] = "unknown"
    professional_investor_type: str | None = Field(default=None, max_length=100)
    certificate_type: str | None = Field(default=None, max_length=50)
    certificate_number: str | None = Field(default=None, min_length=4, max_length=100)
    clear_certificate_number: bool = False
    certificate_valid_until: date | None = None
    nationality_or_region: str | None = Field(default=None, max_length=100)
    contact_email: str | None = Field(default=None, max_length=254)
    contact_phone: str | None = Field(default=None, max_length=50)
    specific_object_status: Literal["unknown", "pending", "confirmed", "expired", "not_applicable"] = "unknown"
    specific_object_confirmed_at: date | None = None
    risk_level: str | None = Field(default=None, max_length=30)
    risk_assessed_at: date | None = None
    risk_expires_at: date | None = None
    qualified_material_status: Literal["unknown", "missing", "valid", "expired", "not_applicable"] = "unknown"
    qualified_material_from: date | None = None
    qualified_material_until: date | None = None
    profile_source_document_id: str | None = None
    suitability_source_document_id: str | None = None
    status: Literal["pending", "confirmed", "historical"] = "pending"
    source: Literal["manual", "directory_reference", "material"] = "manual"
    product_ids: list[str] = Field(default_factory=list, max_length=500)
    notes: str = Field(default="", max_length=2000)
    correction_reason: str | None = Field(default=None, max_length=500)

    @field_validator("product_ids")
    @classmethod
    def unique_investor_products(cls, value):
        if any(not item for item in value) or len(set(value)) != len(value):
            raise ValueError("关联产品不能为空或重复")
        return value

    @model_validator(mode="after")
    def valid_investor_dates(self):
        if self.risk_assessed_at and self.risk_expires_at and self.risk_expires_at < self.risk_assessed_at:
            raise ValueError("风险测评到期日不能早于测评日期")
        if self.qualified_material_from and self.qualified_material_until and self.qualified_material_until < self.qualified_material_from:
            raise ValueError("合格材料到期日不能早于建立日期")
        if self.suitability_class != "professional" and self.professional_investor_type:
            raise ValueError("只有专业投资者可以填写专业投资者类型")
        return self


class InvestorBankAccountSave(Strict):
    revision: int = Field(default=0, ge=0)
    account_name: str = Field(min_length=1, max_length=200)
    account_number: str | None = Field(default=None, min_length=4, max_length=100)
    bank_name: str = Field(min_length=1, max_length=200)
    branch_name: str = Field(default="", max_length=300)
    currency: str = Field(default="CNY", min_length=3, max_length=10)
    status: Literal["active", "inactive"] = "active"
    source_document_id: str | None = None
    product_ids: list[str] = Field(default_factory=list, max_length=500)

    @field_validator("product_ids")
    @classmethod
    def unique_bank_products(cls, value):
        if any(not item for item in value) or len(set(value)) != len(value):
            raise ValueError("账户关联产品不能为空或重复")
        return value


class InvestorShareEventCreate(Strict):
    product_id: str
    share_id: str | None = None
    event_type: Literal[
        "subscription",
        "additional_subscription",
        "redemption",
        "full_redemption",
        "cash_dividend",
        "dividend_reinvestment",
        "transfer",
        "adjustment",
    ]
    evidence_stage: Literal["notice", "application", "accepted", "confirmation"] = "notice"
    application_date: date | None = None
    confirmation_date: date | None = None
    effective_date: date | None = None
    requested_amount: str | None = Field(default=None, max_length=60)
    confirmed_amount: str | None = Field(default=None, max_length=60)
    units_delta: str | None = Field(default=None, max_length=60)
    unit_nav: str | None = Field(default=None, max_length=60)
    fee_amount: str | None = Field(default=None, max_length=60)
    balance_after: str | None = Field(default=None, max_length=60)
    business_ref: str | None = Field(default=None, max_length=150)
    source_mail_item_id: str | None = None
    source_document_id: str | None = None
    supersedes_event_id: str | None = None
    notes: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def valid_share_event(self):
        if self.evidence_stage == "confirmation" and not (
            self.confirmation_date or self.effective_date
        ):
            raise ValueError("确认材料需要填写确认日或生效日")
        return self


class InvestorShareEventStatus(Strict):
    revision: int = Field(ge=1)
    status: Literal["confirmed", "archived", "void"]
    reason: str = Field(min_length=1, max_length=2000)


class InvestorPositionSnapshotCreate(Strict):
    product_id: str
    share_id: str | None = None
    as_of_date: date
    units: str = Field(min_length=1, max_length=60)
    source_mail_item_id: str | None = None
    source_document_id: str | None = None
    notes: str = Field(default="", max_length=2000)


class MaterialBasketChange(Strict):
    version_ids: list[str] = Field(min_length=1, max_length=500)

    @field_validator("version_ids")
    @classmethod
    def unique_versions(cls, value):
        if any(not item for item in value) or len(set(value)) != len(value):
            raise ValueError("资料版本不能为空或重复")
        return value


class MaterialExportCreate(Strict):
    revision: int = Field(ge=1)
    accept_warnings: bool = False


class BusinessMatterFields(Strict):
    product_id: str
    investor_id: str
    share_id: str | None = None
    business_type: Literal["subscription", "purchase", "redemption"]
    opening_settings_version_id: str | None = None
    validate_opening_date: bool = False
    open_date: date | None = None
    application_date: date | None = None
    accepted_date: date | None = None
    confirmation_date: date | None = None
    payment_date: date | None = None
    requested_amount: str | None = Field(default=None, max_length=60)
    confirmed_amount: str | None = Field(default=None, max_length=60)
    confirmed_shares: str | None = Field(default=None, max_length=60)
    fee_amount: str | None = Field(default=None, max_length=60)
    external_business_ref: str | None = Field(default=None, max_length=150)
    exception_explanation: str = Field(default="", max_length=4000)
    notes: str = Field(default="", max_length=4000)

    @field_validator(
        "requested_amount",
        "confirmed_amount",
        "confirmed_shares",
        "fee_amount",
        "external_business_ref",
        mode="before",
    )
    @classmethod
    def empty_business_value_as_null(cls, value):
        return value.strip() or None if isinstance(value, str) else value

    @model_validator(mode="after")
    def chronological_dates(self):
        dates = [
            self.application_date,
            self.accepted_date,
            self.confirmation_date,
            self.payment_date,
        ]
        supplied = [value for value in dates if value is not None]
        if supplied != sorted(supplied):
            raise ValueError("申请、受理、确认和付款日期必须按先后顺序")
        if self.open_date and self.confirmation_date and self.open_date > self.confirmation_date:
            raise ValueError("开放日不能晚于确认日期")
        return self


class BusinessMatterCreate(BusinessMatterFields):
    source_document_id: str | None = None
    source_document_role: Literal[
        "application", "acceptance", "confirmation", "payment", "refund", "other"
    ] = "other"


class BusinessMatterUpdate(BusinessMatterFields):
    revision: int = Field(ge=1)
    reason: str = Field(default="", max_length=2000)


class BusinessMatterTransition(Strict):
    revision: int = Field(ge=1)
    status: Literal[
        "applied",
        "accepted",
        "confirmed",
        "payment_pending",
        "completed",
        "failed",
        "withdrawn",
    ]
    reason: str = Field(min_length=1, max_length=2000)


class BusinessMatterDocumentLink(Strict):
    revision: int = Field(ge=1)
    document_id: str
    evidence_role: Literal[
        "application", "acceptance", "confirmation", "payment", "refund", "other"
    ]


class BusinessMatterMailLink(Strict):
    revision: int = Field(ge=1)
    mail_item_id: str


class BusinessMatterShareEventLink(Strict):
    revision: int = Field(ge=1)
    share_event_id: str


class BusinessMatterRelationRemove(Strict):
    revision: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=2000)


class BusinessMatterPackageCreate(Strict):
    revision: int = Field(ge=1)
    note: str = Field(default="", max_length=2000)


class MailAttachmentConfirmItem(Strict):
    route_id: str
    route_revision: int = Field(ge=1)
    business_matter_id: str
    matter_revision: int = Field(ge=1)


class MailAttachmentBatchConfirm(Strict):
    items: list[MailAttachmentConfirmItem] = Field(min_length=1, max_length=200)
    reason: str = Field(default="", max_length=2000)
    save_rule: bool = False

    @field_validator("items")
    @classmethod
    def unique_routes(cls, value):
        if len({item.route_id for item in value}) != len(value):
            raise ValueError("同一附件不能在一次操作中重复确认")
        return value


class MailAttachmentSelection(Strict):
    route_id: str
    route_revision: int = Field(ge=1)


class MailAttachmentBatchDismiss(Strict):
    items: list[MailAttachmentSelection] = Field(min_length=1, max_length=200)
    reason: str = Field(default="", max_length=2000)

    @field_validator("items")
    @classmethod
    def unique_routes(cls, value):
        if len({item.route_id for item in value}) != len(value):
            raise ValueError("同一附件不能在一次操作中重复整理")
        return value


class MailAttachmentReopen(Revision):
    reason: str = Field(default="", max_length=2000)


class MailAttachmentClassification(Strict):
    revision: int = Field(ge=1)
    category: Literal[
        "subscription_redemption_confirmation",
        "account_opening_feedback",
        "contract",
        "nav",
        "ordinary_notice",
        "pending",
    ]
    reason: str = Field(default="", max_length=2000)


class MailAttachmentUnlink(Strict):
    revision: int = Field(ge=1)
    matter_revision: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=2000)


class CustodianSave(Strict):
    revision: int = Field(default=0, ge=0)
    name: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._-]+$")
    contact_name: str | None = Field(default=None, max_length=100)
    contact_email: str | None = Field(default=None, max_length=254)
    contact_phone: str | None = Field(default=None, max_length=50)
    notes: str = Field(default="", max_length=4000)
    active: bool = True


class AccountOpeningTemplateItemSave(Strict):
    item_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._-]+$")
    label: str = Field(min_length=1, max_length=200)
    required: bool = True
    material_category: str | None = Field(default=None, max_length=40)
    material_type: str | None = Field(default=None, max_length=50)
    scope_type: Literal["manager", "product", "investor", "account"]
    minimum_valid_days: int = Field(default=0, ge=0, le=3650)
    allowed_extensions: list[str] = Field(default_factory=list, max_length=20)
    copies: int = Field(default=1, ge=1, le=20)
    output_filename: str = Field(min_length=1, max_length=255)
    directory_path: str = Field(default="", max_length=500)
    sort_order: int = Field(default=0, ge=0, le=10000)
    notes: str = Field(default="", max_length=2000)

    @field_validator("allowed_extensions")
    @classmethod
    def clean_extensions(cls, value):
        cleaned = []
        for item in value:
            extension = item.strip().lower()
            if not extension.startswith("."):
                extension = "." + extension
            if not re.fullmatch(r"\.[a-z0-9]{1,10}", extension):
                raise ValueError("文件扩展名格式无效")
            if extension not in cleaned:
                cleaned.append(extension)
        return cleaned

    @model_validator(mode="after")
    def matching_rule_present(self):
        if not self.material_category and not self.material_type:
            raise ValueError("清单项至少需要资料类别或资料类型")
        return self


class AccountOpeningTemplateCreate(Strict):
    custodian_id: str
    account_type: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    effective_from: date
    items: list[AccountOpeningTemplateItemSave] = Field(min_length=1, max_length=100)

    @field_validator("items")
    @classmethod
    def unique_template_item_keys(cls, value):
        if len({item.item_key for item in value}) != len(value):
            raise ValueError("清单项标识不能重复")
        return value


class AccountOpeningBatchCreate(Strict):
    product_id: str
    custodian_id: str
    account_type: str = Field(min_length=1, max_length=80)
    investor_id: str | None = None
    account_id: str | None = None


class AccountOpeningAccept(Strict):
    revision: int = Field(ge=1)
    item_ids: list[str] = Field(min_length=1, max_length=100)
    accept_pending_verification: bool = False
    reason: str = Field(default="", max_length=2000)


class AccountOpeningReplace(Strict):
    revision: int = Field(ge=1)
    version_id: str
    accept_pending_verification: bool = False
    reason: str = Field(min_length=1, max_length=2000)


class AccountOpeningPackageCreate(Strict):
    revision: int = Field(ge=1)
    package_kind: Literal["initial", "supplement"]


class CustodianFeedbackCreate(Strict):
    revision: int = Field(ge=1)
    feedback_type: Literal["accepted", "supplement_required", "rejected", "note"]
    content: str = Field(min_length=1, max_length=10000)
    requested_item_ids: list[str] = Field(default_factory=list, max_length=100)
    source_document_id: str | None = None

    @model_validator(mode="after")
    def supplement_items_present(self):
        if self.feedback_type == "supplement_required" and not self.requested_item_ids:
            raise ValueError("补件反馈至少需要一个清单项")
        return self


class FixedOpeningRule(Strict):
    mode: Literal[
        "none", "weekly", "monthly", "quarterly", "monthly_nth_weekday",
        "quarterly_first_n_trading_days", "manual",
    ] = "none"
    weekdays: list[int] = Field(default_factory=list, max_length=7)
    day: int | None = Field(default=None, ge=1, le=31)
    month_end: bool = False
    short_month_policy: Literal["month_end", "skip"] = "month_end"
    calendar_basis: Literal["trading_day", "workday"] = "trading_day"
    archive_only: bool = False
    nth: int | None = Field(default=None, ge=1, le=5)
    quarter_month: int | None = Field(default=None, ge=1, le=3)
    business_days: int | None = Field(default=None, ge=1, le=20)
    holiday_policy: Literal["postpone", "skip"] = "skip"
    same_week_only: bool = False
    cutoff: str = Field(default="15:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")

    @field_validator("weekdays")
    @classmethod
    def valid_weekdays(cls, value):
        if any(day < 0 or day > 6 for day in value) or len(set(value)) != len(value):
            raise ValueError("星期必须为 0–6 且不能重复")
        return sorted(value)

    @model_validator(mode="after")
    def fields_for_mode(self):
        if self.mode in {"monthly", "quarterly"} and not self.month_end and self.day is None:
            raise ValueError("请选择固定日期或月末")
        if self.mode == "quarterly" and self.quarter_month is None:
            raise ValueError("请选择季度内第几个月")
        if self.mode == "weekly" and not self.weekdays:
            raise ValueError("每周规则至少选择一个星期")
        if self.mode == "monthly_nth_weekday" and (
            len(self.weekdays) != 1 or self.nth is None
        ):
            raise ValueError("月度规则需要一个星期和第 N 周")
        if self.mode == "quarterly_first_n_trading_days" and (
            self.quarter_month is None or self.business_days is None
        ):
            raise ValueError("季度规则需要季度内月份和前 N 个交易日")
        return self


class ProductOperationRuleCreate(Strict):
    effective_from: date
    share_class_ids: list[str] = Field(default_factory=list, max_length=100)
    custodian_name: str | None = Field(default=None, max_length=200)
    registrar_name: str | None = Field(default=None, max_length=200)
    administrator_name: str | None = Field(default=None, max_length=200)
    closed_ended: bool = False
    closed_period_end: date | None = None
    subscription_rule: FixedOpeningRule = Field(default_factory=FixedOpeningRule)
    redemption_rule: FixedOpeningRule = Field(default_factory=FixedOpeningRule)
    subscription_confirm_offset: int = Field(default=0, ge=0, le=60)
    subscription_confirm_basis: Literal["calendar_day", "trading_day"] = "trading_day"
    redemption_confirm_offset: int = Field(default=0, ge=0, le=60)
    redemption_confirm_basis: Literal["calendar_day", "trading_day"] = "trading_day"
    redemption_payment_offset: int = Field(default=0, ge=0, le=60)
    redemption_payment_basis: Literal["calendar_day", "trading_day"] = "trading_day"
    nav_frequency: Literal["daily", "weekly", "monthly", "off"] = "daily"
    disclosure_frequency: Literal["monthly", "quarterly", "semiannual", "annual", "event_driven"] = "quarterly"
    disclosure_months: list[int] = Field(default_factory=list, max_length=12)
    disclosure_day: int | None = Field(default=None, ge=1, le=31)
    term_end: date | None = None
    source_document_id: str | None = None
    source_page: str | None = Field(default=None, max_length=50)
    source_note: str = Field(min_length=1, max_length=4000)

    @field_validator("share_class_ids", "disclosure_months")
    @classmethod
    def unique_values(cls, value):
        if len(value) != len(set(value)):
            raise ValueError("列表值不能重复")
        return value

    @field_validator("disclosure_months")
    @classmethod
    def valid_months(cls, value):
        if any(month < 1 or month > 12 for month in value):
            raise ValueError("披露月份必须为 1–12")
        return sorted(value)

    @model_validator(mode="after")
    def coherent_product_rule(self):
        if self.closed_ended and (
            self.subscription_rule.mode not in {"none", "manual"}
            or self.redemption_rule.mode not in {"none", "manual"}
        ):
            raise ValueError("封闭式产品不能配置固定申赎开放规则")
        if self.closed_period_end and self.closed_period_end < self.effective_from:
            raise ValueError("封闭期结束日不能早于规则生效日")
        if bool(self.disclosure_months) != bool(self.disclosure_day):
            raise ValueError("披露月份和披露日需同时填写或同时留空")
        return self


class ProductOperationExceptionCreate(Strict):
    event_date: date
    business_type: Literal["subscription", "redemption", "both"]
    action: Literal["open", "close"]
    cutoff: str | None = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    note: str = Field(min_length=1, max_length=4000)
    source_document_id: str | None = None


class ProductOperationExceptionCancel(Strict):
    revision: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=2000)


class OperationWorkItemUpdate(Strict):
    revision: int = Field(ge=1)
    status: Literal["open", "waiting", "completed"]
    waiting_on: Literal["custodian", "registrar", "investor"] | None = None
    reason: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def waiting_party_required(self):
        if self.status == "waiting" and self.waiting_on is None:
            raise ValueError("等待状态需要选择外部方")
        if self.status != "waiting" and self.waiting_on is not None:
            raise ValueError("仅等待状态可以设置外部方")
        return self


class MailArchiveItem(Strict):
    item_id: str
    revision: int = Field(ge=1)


class MailArchiveBatch(Strict):
    items: list[MailArchiveItem] = Field(min_length=1, max_length=50)

    @field_validator("items")
    @classmethod
    def unique_mail_ids(cls, value):
        if len({item.item_id for item in value}) != len(value):
            raise ValueError("同一邮件不能重复归档")
        return value


class OpeningFolderCreate(Strict):
    product_id: str
    title: str = Field(default="开户资料", min_length=1, max_length=200)
    notes: str = Field(default="", max_length=4000)
    document_ids: list[str] = Field(default_factory=list, max_length=100)


class OpeningFolderUpdate(Strict):
    revision: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=200)
    notes: str = Field(default="", max_length=4000)
    document_ids: list[str] = Field(max_length=100)


class OpeningFolderExportCreate(Strict):
    revision: int = Field(ge=1)


class BusinessWorkStatusUpdate(Strict):
    exception_explanation: str | None = Field(default=None, min_length=1, max_length=4000)
    revision: int = Field(ge=1)
    work_status: Literal["pending", "completed", "cancelled"]
    reason: str = Field(default="", max_length=2000)


class ProductReminderSave(Strict):
    base_version_id: str | None = None
    disclosure_months: list[int] = Field(default_factory=list, max_length=12)
    disclosure_day: int | None = Field(default=None, ge=1, le=31)
    term_end: date | None = None

    @model_validator(mode="after")
    def validate_reminders(self):
        if any(month < 1 or month > 12 for month in self.disclosure_months):
            raise ValueError("提醒月份必须为 1–12")
        if len(set(self.disclosure_months)) != len(self.disclosure_months):
            raise ValueError("提醒月份不能重复")
        if bool(self.disclosure_months) != bool(self.disclosure_day):
            raise ValueError("提醒月份和日期需要同时填写")
        return self


class ProductOpeningSave(Strict):
    base_version_id: str | None = None
    effective_from: date
    redemption_rule: FixedOpeningRule
    source_note: str = Field(default="", max_length=4000)
