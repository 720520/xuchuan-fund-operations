import { useEffect, useState } from "react";

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}
export async function api<T = unknown>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch("/api" + path, {
    credentials: "same-origin",
    ...options,
    headers: {
      ...(options.body && !(options.body instanceof FormData)
        ? { "Content-Type": "application/json" }
        : {}),
      ...options.headers,
    },
  });
  const body = await response.json().catch(() => ({ detail: "响应内容不可读" }));
  if (!response.ok) {
    if (response.status === 401 && path !== "/auth/login")
      window.dispatchEvent(new Event("session-expired"));
    const detail = Array.isArray(body.detail)
      ? body.detail
          .map((x: { msg: string; loc: string[] }) => `${x.loc?.slice(1).join(".")}: ${x.msg}`)
          .join("；")
      : body.detail;
    throw new ApiError(detail || `请求失败 (${response.status})`, response.status);
  }
  return body as T;
}
export const post = <T = unknown>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
export const put = <T = unknown>(path: string, body: unknown) =>
  api<T>(path, { method: "PUT", body: JSON.stringify(body) });

export async function downloadFile(path: string, fallbackName: string) {
  const response = await fetch("/api" + path, { credentials: "same-origin" });
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: "响应内容不可读" }));
    if (response.status === 401) window.dispatchEvent(new Event("session-expired"));
    const detail = Array.isArray(body.detail)
      ? body.detail
          .map((item: { msg?: string; loc?: string[] }) =>
            `${item.loc?.slice(1).join(".") || "参数"}: ${item.msg || "无效"}`,
          )
          .join("；")
      : body.detail;
    throw new ApiError(detail || `下载失败 (${response.status})`, response.status);
  }
  const disposition = response.headers.get("content-disposition") || "";
  const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  let filename = fallbackName;
  if (encoded) {
    try {
      filename = decodeURIComponent(encoded);
    } catch {
      filename = fallbackName;
    }
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

export function useResource<T>(path: string | null, revision: number) {
  const [state, setState] = useState<{
    path: string | null;
    data?: T;
    error?: string;
    loading: boolean;
  }>({ path, loading: true });
  useEffect(() => {
    if (!path) {
      setState({ path, loading: false });
      return;
    }
    const controller = new AbortController();
    setState((s) => ({ path, data: s.path === path ? s.data : undefined, loading: true }));
    api<T>(path, { signal: controller.signal })
      .then((data) => setState({ path, data, loading: false }))
      .catch((e) => {
        if (!controller.signal.aborted) setState({ path, error: e.message, loading: false });
      });
    return () => controller.abort();
  }, [path, revision]);
  return state.path === path ? state : { path, loading: true };
}

export type Permission = {
  member: boolean;
  read: boolean;
  write: boolean;
  admin: boolean;
  download: boolean;
  all_products: boolean;
  archive: boolean;
  investor_read: boolean;
  investor_write: boolean;
  roles: string[];
};
export type ProductFiling = {
  id: string;
  code: string;
  name: string;
  currency: string;
  strategy: string;
  shares: string[];
  status: "in_progress" | "completed";
  product_id: string | null;
  created_at: string;
  completed_at: string | null;
};
export type Manager = { id: string; name: string; group_id: string; permissions: Permission };
export type Me = { id: string; name: string; email: string; managers: Manager[] };
export type TotalSharesBasis = {
  value: string;
  valuation_date: string;
  source: string;
  label: string;
  document_id: string | null;
  filename: string | null;
  location: string;
};
export type NavEvidence = {
  document_id: string; filename: string; row_key: string | null; received_at: string;
  mail_item_id: string | null; mail_title: string | null; mail_category: string | null;
  sender: string | null;
};
export type Nav = {
  id: string;
  product_id: string;
  share_id: string;
  valuation_date: string;
  unit_nav: string;
  accumulated_nav: string | null;
  net_assets: string | null;
  total_shares: string | null;
  total_shares_basis?: TotalSharesBasis | null;
  source: string;
  received_at: string;
  document_id: string | null;
  actor_name?: string;
  actor_id: string | null;
  validation: { rule: string; message: string; overridable: boolean }[];
  reported_metrics: Record<string, string>;
  reversal?: boolean;
  effective?: boolean;
  share_name?: string | null;
  evidence?: NavEvidence[];
};
export type Share = { id: string; name: string; latest: Nav | null };
export type Product = {
  id: string;
  code: string;
  name: string;
  currency: string;
  strategy: string;
  custodian_name: string | null;
  custodian_url: string | null;
  operations_revision: number;
  expected: boolean;
  frequency: "daily" | "weekly" | "off";
  weekday: number;
  cutoff: string;
  lifecycle_status: "active" | "liquidating" | "liquidated" | "archived";
  lifecycle_date: string | null;
  lifecycle_reason: string | null;
  lifecycle_updated_at: string | null;
  lifecycle_updated_by: string | null;
  shares: Share[];
};
export type CustodianInstitution = {
  id: string;
  manager_id: string;
  name: string;
  code: string;
  contact_name: string | null;
  contact_email: string | null;
  contact_phone: string | null;
  notes: string;
  active: boolean;
  revision: number;
};
export type AccountOpeningTemplateItem = {
  id: string;
  item_key: string;
  label: string;
  required: boolean;
  material_category: string | null;
  material_type: string | null;
  scope_type: "manager" | "product" | "investor" | "account";
  minimum_valid_days: number;
  allowed_extensions: string[];
  copies: number;
  output_filename: string;
  directory_path: string;
  sort_order: number;
  notes: string;
};
export type AccountOpeningTemplate = {
  id: string;
  manager_id: string;
  custodian_id: string;
  account_type: string;
  name: string;
  version_no: number;
  status: "active" | "retired";
  effective_from: string;
  items: AccountOpeningTemplateItem[];
};
export type AccountOpeningBatchItem = {
  id: string;
  item_snapshot: AccountOpeningTemplateItem;
  suggested_version_id: string | null;
  selected_version_id: string | null;
  quality_status: "ready" | "needs_confirmation" | "missing" | "expired";
  decision_status: "suggested" | "accepted" | "replaced" | "missing" | "expired";
  decision_note: string;
  label: string;
  required: boolean;
  scope_type: "manager" | "product" | "investor" | "account";
  material_type: string | null;
  version: null | {
    id: string;
    version_no: number;
    document_id: string;
    filename: string;
    canonical_name: string;
    verification_status: string;
    valid_until: string | null;
    sha256: string;
  };
};
export type AccountOpeningBatch = {
  id: string;
  manager_id: string;
  product_id: string;
  custodian_id: string;
  template_id: string;
  investor_id: string | null;
  account_id: string | null;
  account_type: string;
  status: "draft" | "submitted" | "supplement_required" | "supplement_submitted" | "completed" | "rejected";
  revision: number;
  created_at: string;
  product: { id: string; code: string; name: string };
  custodian: { id: string; code: string; name: string };
  items: AccountOpeningBatchItem[];
  groups: Record<"ready" | "needs_confirmation" | "missing" | "expired", string[]>;
  packages: Array<{
    id: string;
    round_no: number;
    package_kind: "initial" | "supplement";
    sha256: string;
    size: number;
    created_at: string;
    download_url: string;
  }>;
  feedback: Array<{
    id: string;
    round_no: number;
    feedback_type: "accepted" | "supplement_required" | "rejected" | "note";
    content: string;
    requested_item_ids: string[];
    created_at: string;
  }>;
};
export type FixedOpeningRule = {
  mode: "none" | "weekly" | "monthly" | "quarterly" | "monthly_nth_weekday" | "quarterly_first_n_trading_days" | "manual";
  day?: number | null; month_end?: boolean; short_month_policy?: "month_end" | "skip";
  calendar_basis?: "trading_day" | "workday"; archive_only?: boolean;
  weekdays: number[];
  nth: number | null;
  quarter_month: number | null;
  business_days: number | null;
  holiday_policy: "postpone" | "skip";
  same_week_only: boolean;
  cutoff: string;
};
export type ProductOperationRule = {
  id: string; product_id: string; version_no: number; status: "active" | "superseded";
  effective_from: string; effective_to: string | null; share_class_ids: string[];
  custodian_name: string | null; registrar_name: string | null; administrator_name: string | null;
  closed_ended: boolean; closed_period_end: string | null;
  subscription_rule: FixedOpeningRule; redemption_rule: FixedOpeningRule;
  subscription_confirm_offset: number; subscription_confirm_basis: "calendar_day" | "trading_day";
  redemption_confirm_offset: number; redemption_confirm_basis: "calendar_day" | "trading_day";
  redemption_payment_offset: number; redemption_payment_basis: "calendar_day" | "trading_day";
  nav_frequency: "daily" | "weekly" | "monthly" | "off";
  disclosure_frequency: "monthly" | "quarterly" | "semiannual" | "annual" | "event_driven";
  disclosure_months: number[]; disclosure_day: number | null; term_end: string | null;
  source_document_id: string | null; source_filename: string | null; source_page: string | null;
  source_note: string; confirmed_at: string;
};
export type ProductOperationException = {
  id: string; event_date: string; business_type: "subscription" | "redemption" | "both";
  action: "open" | "close"; cutoff: string | null; note: string;
  source_document_id: string | null; status: "active" | "cancelled"; revision: number; created_at: string;
};
export type ProductOperationRulePayload = { versions: ProductOperationRule[]; exceptions: ProductOperationException[] };
export type OperationWorkItem = {
  id: string; source?: string; product_id: string | null; product_name?: string | null; product_code?: string | null;
  rule_version_id?: string | null; rule_version_no?: number | null; kind?: string; business_date?: string | null;
  due_at?: string | null; title: string; subtitle?: string; status?: string; waiting_on?: string | null;
  uncertain?: boolean; uncertainty_reason?: string; target_type: string; target_id: string | null;
  revision?: number;
};
export type OperationsWorkbench = {
  as_of: string;
  counts: Record<"today" | "next_7_days" | "waiting_external" | "missing_materials" | "overdue" | "pending_mail" | "batchable", number>;
  truncated: Record<"today" | "next_7_days" | "waiting_external" | "missing_materials" | "overdue" | "pending_mail" | "batchable", boolean>;
  groups: Record<"today" | "next_7_days" | "waiting_external" | "missing_materials" | "overdue" | "pending_mail" | "batchable", OperationWorkItem[]>;
};
export type History = {
  effective: Nav[];
  versions: Nav[];
  series: { date: string; nav: string; nav_change: string; nav_drawdown: string }[];
  metric_basis: string;
};
export type Candidate = {
  product_code?: string;
  product_name?: string;
  share_class?: string;
  valuation_date?: string;
  unit_nav?: string;
  source_basis?: string;
  currency?: string;
};
export type ProductCandidateGroup = {
  key: string;
  document: Pick<Doc, "id" | "filename" | "source">;
  candidate: Candidate;
  source_count: number;
  name_variants: string[];
  code_variants?: { code: string; shares: string[] }[];
  share_code_product_id?: string | null;
  matching_products: { id: string; code: string; name: string }[];
};
export type ProductCandidateResult = { id: string; parse_status: string; requeued_documents: number };
export type Doc = {
  uploader_name?: string | null;
  id: string;
  product_id: string | null;
  filename: string;
  sha256: string;
  size: number;
  source: string;
  received_at: string;
  parent_id: string | null;
  metadata_json: { subject?: string; from?: string; material_category?: string; archive_document_id?: string; archive_member_path?: string };
  extraction?: ArchiveExtraction | null;
  category?: string | null;
  material_type?: string | null;
  title?: string | null;
  business_date?: string | null;
  period_start?: string | null;
  period_end?: string | null;
  notes?: string;
  sensitivity?: "standard" | "investor_sensitive";
  material_status?: "pending" | "organized";
  organization_source?: "manual" | "automatic" | "system_parse" | null;
  material_revision?: number;
  logical_material_id?: string;
  canonical_name?: string;
  logical_revision?: number;
  material_version_id?: string;
  version_no?: number;
  version_revision?: number;
  version_count?: number;
  valid_from?: string | null;
  valid_until?: string | null;
  verification_status?: "pending_verification" | "valid" | "expired" | "disabled";
  stored_verification_status?: "pending_verification" | "valid" | "expired" | "disabled";
  verified_by?: string | null;
  verified_at?: string | null;
  source_type?: string;
  supersedes_version_id?: string | null;
  manager_scope?: boolean;
  logical_product_ids?: string[];
  logical_investor_ids?: string[];
  account_ids?: string[];
  business_ids?: string[];
  organized_at?: string | null;
  organized_by?: string | null;
  products?: { id: string; name: string }[];
  product_ids?: string[];
  investors?: { id: string; display_name: string; investor_type: string }[];
  investor_ids?: string[];
  job: null | {
    id: string;
    status: string;
    result: {
      errors?: { reason: string; candidate?: Candidate }[];
      record_ids?: string[];
      record_count?: number;
      parser_version?: string;
      skip_reason?: string;
    };
  };
};
export type LogicalMaterialDetail = {
  id: string;
  manager_id: string;
  canonical_name: string;
  material_type: string | null;
  sensitivity: "standard" | "investor_sensitive";
  revision: number;
  scopes: { id: string; scope_type: "manager" | "product" | "investor" | "account" | "business"; scope_id: string }[];
  versions: {
    id: string;
    version_no: number;
    document_id: string;
    filename: string;
    sha256: string;
    size: number;
    received_at: string;
    source_type: string;
    supersedes_version_id: string | null;
    valid_from: string | null;
    valid_until: string | null;
    verification_status: "pending_verification" | "valid" | "expired" | "disabled";
    stored_verification_status: "pending_verification" | "valid" | "expired" | "disabled";
    verified_by: string | null;
    verified_at: string | null;
    revision: number;
  }[];
};
export type DocPage = {
  items: Doc[];
  total: number;
  limit: number;
  offset: number;
  counts: {
    all: number;
    pending: number;
    linked: number;
    attention: number;
    work: number;
  };
};
export type MaterialBasket = {
  basket_id: string | null;
  revision: number;
  items: {
    id: string;
    version_id: string;
    logical_material_id: string;
    document_id: string | null;
    canonical_name: string;
    filename: string | null;
    output_filename: string | null;
    version_no: number;
    sha256: string | null;
    size: number | null;
    verification_status: "pending_verification" | "valid" | "expired" | "disabled" | null;
    valid_until: string | null;
    added_at: string;
    accessible: boolean;
  }[];
  issues: {
    level: "error" | "warning";
    code: string;
    item_id: string;
    message: string;
    duplicate_of_item_id?: string;
  }[];
  can_export: boolean;
  requires_confirmation: boolean;
};
export type MaterialExportResult = {
  id: string;
  created_at: string;
  item_count: number;
  size: number;
  sha256: string;
  download_url: string;
};
export type MaterialExportSummary = {
  id: string;
  created_at: string;
  item_count: number;
  size: number;
  sha256: string;
};
export type MaterialBulkResult = {
  batch_id: string;
  summary: Record<"created" | "duplicate_reused" | "conflict" | "failed", number>;
  results: {
    filename: string;
    status: "created" | "duplicate_reused" | "conflict" | "failed";
    message: string;
    document_id?: string;
    version_id?: string;
  }[];
};
export type MaterialWorkspaceSummary = {
  products: {
    id: string;
    material_count: number;
    attention_count: number;
    relation_count: number;
  }[];
  investors: {
    id: string;
    material_count: number;
    attention_count: number;
    relation_count: number;
    checklist_counts: Record<string, number>;
  }[];
  relations: {
    product_id: string;
    investor_id: string;
    material_count: number;
    attention_count: number;
    holding_status: "active" | "historical" | "confirmed";
    relation_source: "position" | "transaction" | "administrator";
    current_units: string | null;
    as_of_date: string | null;
  }[];
};
export type InvestorBankAccount = {
  id: string;
  investor_id: string;
  account_name: string;
  account_number_masked: string;
  bank_name: string;
  branch_name: string;
  currency: string;
  status: "active" | "inactive";
  source_document_id?: string | null;
  product_ids: string[];
  revision: number;
  created_at: string;
  updated_at: string;
};
export type Investor = {
  id: string;
  manager_id: string;
  investor_type:
    | "individual"
    | "institution"
    | "fund_product"
    | "asset_management"
    | "manager_co_investment"
    | "other";
  display_name: string;
  status: "pending" | "confirmed" | "historical";
  source: "manual" | "directory_reference" | "material";
  notes: string;
  revision: number;
  created_at: string;
  updated_at: string;
  product_ids: string[];
  products: { id: string; name: string }[];
  material_count: number;
  suitability_class?: "ordinary" | "professional" | "unknown";
  professional_investor_type?: string | null;
  certificate_type?: string | null;
  certificate_number_masked?: string | null;
  certificate_valid_until?: string | null;
  nationality_or_region?: string | null;
  contact_email?: string | null;
  contact_phone?: string | null;
  specific_object_status?: string | null;
  specific_object_confirmed_at?: string | null;
  risk_level?: string | null;
  risk_assessed_at?: string | null;
  risk_expires_at?: string | null;
  qualified_material_status?: string | null;
  qualified_material_from?: string | null;
  qualified_material_until?: string | null;
  profile_source_document_id?: string | null;
  suitability_source_document_id?: string | null;
  bank_accounts?: InvestorBankAccount[];
};
export type InvestorShareEvent = {
  id: string;
  investor_id: string;
  product_id: string;
  product_name: string;
  share_id: string | null;
  share_name: string | null;
  event_type: "subscription" | "additional_subscription" | "redemption" | "full_redemption" | "cash_dividend" | "dividend_reinvestment" | "transfer" | "adjustment";
  evidence_stage: "notice" | "application" | "accepted" | "confirmation";
  status: "pending" | "confirmed" | "archived" | "void";
  application_date: string | null;
  confirmation_date: string | null;
  effective_date: string | null;
  requested_amount: string | null;
  confirmed_amount: string | null;
  units_delta: string | null;
  unit_nav: string | null;
  fee_amount: string | null;
  balance_after: string | null;
  business_ref: string | null;
  source_mail_item_id: string | null;
  source_mail_title: string | null;
  source_document_id: string | null;
  source_document_name: string | null;
  supersedes_event_id: string | null;
  notes: string;
  revision: number;
  created_at: string;
  confirmed_at: string | null;
};
export type InvestorShareLedger = {
  events: InvestorShareEvent[];
  positions: {
    product_id: string;
    product_name: string;
    share_id: string | null;
    share_name: string | null;
    confirmed_units: string | null;
    latest_snapshot_units: string | null;
    snapshot_as_of_date: string | null;
    difference: string | null;
    current_units: string | null;
    current_as_of_date: string | null;
    reviewed_exit?: {
      change_id: string;
      confirmation_date: string;
      document_ids: string[];
      mail_item_ids: string[];
      matter_ids: string[];
    } | null;
    current_source:
      | "snapshot"
      | "event_balance"
      | "snapshot_plus_events"
      | "event_balance_plus_events"
      | "unconfirmed";
  }[];
  snapshots: {
    id: string;
    product_id: string;
    product_name: string;
    share_id: string | null;
    share_name: string | null;
    as_of_date: string;
    units: string;
    source_mail_item_id: string | null;
    source_document_id: string | null;
    notes: string;
  }[];
};
export type BusinessMatterWarning = {
  code: string;
  message: string;
  related_ids?: string[];
};
export type BusinessMatter = {
  id: string;
  manager_id: string;
  product_id: string;
  product_name: string;
  investor_id: string;
  investor_name: string;
  share_id: string | null;
  share_name: string | null;
  business_type: "subscription" | "purchase" | "redemption";
  status: "draft" | "applied" | "accepted" | "confirmed" | "payment_pending" | "completed" | "failed" | "withdrawn";
  work_status: "pending" | "completed" | "cancelled";
  open_date: string | null;
  application_date: string | null;
  accepted_date: string | null;
  confirmation_date: string | null;
  payment_date: string | null;
  requested_amount: string | null;
  confirmed_amount: string | null;
  confirmed_shares: string | null;
  fee_amount: string | null;
  external_business_ref: string | null;
  exception_explanation: string;
  notes: string;
  revision: number;
  created_at: string;
  updated_at: string;
  warnings: BusinessMatterWarning[];
};
export type BusinessMatterDetail = BusinessMatter & {
  documents: {
    id: string;
    document_id: string;
    evidence_role: "application" | "acceptance" | "confirmation" | "payment" | "refund" | "other";
    filename: string;
    size: number;
    media_type: string;
    created_at: string;
  }[];
  mails: {
    id: string;
    mail_item_id: string;
    subject: string;
    sender: string;
    received_at: string;
    created_at: string;
  }[];
  share_events: {
    id: string;
    share_event_id: string;
    created_at: string;
    event: InvestorShareEvent;
  }[];
  timeline: {
    id: string;
    event_type: string;
    actor_name: string | null;
    occurred_at: string;
    details: Record<string, unknown>;
  }[];
  packages: {
    id: string;
    matter_revision: number;
    filename: string;
    sha256: string;
    size: number;
    item_count: number;
    note: string;
    created_by: string;
    created_at: string;
    download_url: string;
  }[];
};
export type ProductInvestorShareLedger = {
  product: { id: string; name: string; code: string };
  investors: {
    investor: {
      id: string;
      display_name: string;
      investor_type: Investor["investor_type"];
      suitability_class: Investor["suitability_class"];
      status: Investor["status"];
    };
    ledger: InvestorShareLedger;
  }[];
};
export type Task = {
  id: string;
  material_kind?: "valuation" | "nav" | null;
  source_document?: { id: string; filename: string } | null;
  mail_item_id: string | null;
  mail_item_category: string | null;
  kind: string;
  status: string;
  revision: number;
  assignee_id: string | null;
  assignee_name: string | null;
  product_id: string | null;
  product_name: string;
  share_id: string | null;
  valuation_date: string | null;
  created_at: string;
  investor_name?: string | null;
  investor_share_event?: InvestorShareEvent | null;
  investor_position_snapshot?: (InvestorShareLedger["snapshots"][number] & {
    investor_id: string;
  }) | null;
  payload: {
    next_action?: "register_product" | null;
    valuation_product_id?: string;
    extraction_job_id?: string;
    filename?: string;
    position_change_id?: string;
    expectation_id?: string;
    due_date?: string;
    cutoff?: string;
    followup_date?: string;
    followup_time?: string;
    stage?: string;
    last_resend?: { actor_id: string; at: string; reason: string };
    document_id?: string;
    errors?: { reason?: string; message?: string; candidate?: Candidate }[];
    error?: string;
    share_event_id?: string;
    snapshot_id?: string;
    investor_id?: string;
    source_mail_item_id?: string | null;
    reason?: string;
    message?: string;
    missing_units?: boolean;
    missing_mail?: boolean;
    difference?: string;
    as_of_date?: string;
  };
  candidates: Nav[];
  resolution: unknown;
};
export type Audit = {
  id: string;
  action: string;
  actor_name: string;
  created_at: string;
  object_id: string;
  details: unknown;
};
export type Member = {
  user_id: string;
  name: string;
  email: string;
  roles: string[];
  product_ids: string[];
  can_download: boolean;
};
export type Mailbox = {
  id: string;
  label: string;
  host: string;
  port: number;
  tls: "ssl" | "starttls";
  username: string;
  since: string;
  all_folders: boolean;
  send_id: boolean;
  enabled: boolean;
  credential_configured: boolean;
  last_sync: string | null;
  error: string | null;
};
export type MailItem = {
  id: string;
  document_id: string;
  category: string;
  title: string;
  sender: string;
  business_date: string | null;
  handling_mode: "task" | "receipt" | "pending" | "archive";
  priority: "high" | "normal" | "low";
  confidence: number;
  classification_source: string;
  status: "pending" | "received" | "completed";
  revision: number;
  excerpt: string;
  created_at: string;
  attachment_count: number;
  receipt_count: number;
  products: { id: string; name: string }[];
  sources: { mailbox: string; username: string; folder: string }[];
  action: null | {
    id: string;
    suggested_action: string;
    due_at: string | null;
    status: "open" | "completed" | "cancelled";
    revision: number;
  };
};
export type MailAttachmentCandidate = {
  id: string;
  business_matter_id: string;
  score: number;
  confidence_level: "high" | "medium" | "low";
  reasons: { code: string; message: string }[];
  product_name: string;
  investor_name: string;
  business_type: "subscription" | "purchase" | "redemption";
  external_business_ref: string | null;
  matter_status: BusinessMatter["status"];
  matter_revision: number;
};
export type MailAttachmentRoute = {
  id: string;
  manager_id: string;
  mail_item_id: string;
  document_id: string;
  category: "subscription_redemption_confirmation" | "account_opening_feedback" | "contract" | "nav" | "ordinary_notice" | "pending";
  category_label: string;
  classification_source: "rule" | "manual";
  confidence_level: "high" | "medium" | "low";
  status: "pending" | "suggested" | "confirmed" | "dismissed";
  duplicate_of_document_id: string | null;
  confirmed_business_matter_id: string | null;
  confirmed_matter_revision: number | null;
  filename: string;
  size: number;
  sha256: string;
  mail_subject: string;
  mail_sender: string;
  mail_created_at: string;
  revision: number;
  candidates: MailAttachmentCandidate[];
  decisions: {
    id: string;
    decision: "confirmed" | "corrected" | "unlinked" | "classification_corrected" | "dismissed" | "reopened";
    business_matter_id: string | null;
    actor_id: string;
    reason: string;
    details: Record<string, unknown>;
    created_at: string;
  }[];
};
export type ArchiveExtraction = {
  id: string; document_id: string; filename: string; status: "queued" | "succeeded" | "needs_review";
  revision: number; error: string | null; attempts: number; updated_at: string; success_count: number;
  empty_count?: number;
  failures: { filename: string; reason: string }[];
};

export type MailDetail = {
  extractions?: ArchiveExtraction[];
  id: string;
  document_id: string;
  subject: string;
  sender: string;
  to: string;
  cc: string;
  sent_at: string;
  received_at: string;
  body: string;
  body_html: string | null;
  external_image_count?: number;
  unavailable_image_count?: number;
  category: string;
  business_date: string | null;
  sources: { mailbox: string; username: string; folder: string }[];
  attachments: {
    id: string;
    filename: string;
    size: number;
    media_type: string;
    sha256: string;
    archive_document_id?: string;
  }[];
};

export const mailCategoryLabel = (s: string) =>
  ({
    nav_valuation: "净值 / 估值", virtual_nav: "虚拟净值 / 业绩报酬估算",
    futures_settlement: "期货结算",
    reconciliation_data: "对账 / 数据包",
    risk_monitoring: "风险 / 投监",
    open_day_calendar: "开放日 / 日历",
    contract_seal: "合同 / 用印",
    investor_redemption: "申赎 / 投资者",
    security: "安全提醒",
    action_required: "业务待办",
    completion_receipt: "完成通知",
    marketing: "营销信息",
    unknown: "待分类",
  })[s] || s;

export const sourceLabel = (s: string) =>
  ({
    manual: "人工录入",
    upload: "手动上传",
    email: "托管邮件",
    consolidated: "资料补全",
    valuation_table: "估值表单位净值",
    mail_attachment: "邮件附件",
    email_attachment: "邮件附件",
    lifecycle_material: "生命周期材料",
    business_material: "业务材料",
    directory_import: "待整理目录导入",
  })[s] || s;
export const taskLabel = (s: string, payload?: { next_action?: string | null }) =>
  payload?.next_action === "register_product" ? "产品待建档" :
  ({
    parse: "解析待确认",
    conflict: "净值冲突",
    validation: "校验异常",
    missing: "材料未到",
    mailbox: "邮箱连接异常",
    archive_extraction: "附件解压待处理",
    valuation: "估值版本待核对",
    investor_share: "投资者份额异常",
  })[s] || s;
export const stageLabel = (s: string) =>
  ({
    queued: "等待解析",
    processing: "处理中",
    review: "待人工确认",
    completed: "解析完成",
    manual_completed: "人工补录完成",
    open: "待处理",
    in_progress: "备案中",
    resolved: "已解决",
  })[s] || s;
export const lifecycleLabel = (s: string) =>
  ({
    active: "运作中",
    liquidating: "清算中",
    liquidated: "已清算",
    archived: "已归档",
  })[s] || s;
export { number } from "./format";
export const timestamp = (s: string | null | undefined) =>
  s
    ? new Date(s).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false })
    : "尚未同步";
export function previousFriday() {
  const d = new Date();
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(d);
  const part = (type: string) => parts.find((p) => p.type === type)!.value;
  const local = new Date(`${part("year")}-${part("month")}-${part("day")}T12:00:00Z`);
  const days = (local.getUTCDay() + 2) % 7 || 7;
  local.setUTCDate(local.getUTCDate() - days);
  return local.toISOString().slice(0, 10);
}

export function previousWeekday() {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const part = (type: string) => parts.find((p) => p.type === type)!.value;
  const local = new Date(`${part("year")}-${part("month")}-${part("day")}T12:00:00Z`);
  do {
    local.setUTCDate(local.getUTCDate() - 1);
  } while ([0, 6].includes(local.getUTCDay()));
  return local.toISOString().slice(0, 10);
}
