export type Snapshot = { id: string | null; date: string; units: string | null; document_id: string | null; mail_item_id: string | null };
export type PositionChange = {
  id: string; manager_id: string; product_id: string; investor_id: string; share_id: string | null;
  product_name: string; investor_name: string; share_name: string; delta: string | null; change_kind: "balance" | "missing";
  before: Snapshot; after: Snapshot; status: "needs_document" | "needs_review" | "completed";
  business_type: string | null; confirmation_date: string | null; notes: string; review_reason: string | null;
  missing_reason: string | null; revision: number; completed_at: string | null;
  transaction_details?: { document_id?: string | null; confirmed_shares?: string | null; confirmed_amount?: string | null; business_ref?: string };
  documents: { id: string; document_id: string; filename: string; mail_item_id: string | null; method: string; recognized: { business_type: string; confirmation_date: string; units?: string; amount?: string; business_ref?: string; share_match_note?: string | null }[] }[];
  matters: { id: string; revision: number; business_type: string; work_status: string; confirmation_date?: string | null; confirmed_shares?: string | null; confirmed_amount?: string | null }[];
};
export const stages = { needs_document: "待补依据", needs_review: "待核对", completed: "已办结" };
export const kinds: Record<string, string> = { subscription: "认购", purchase: "申购", redemption: "赎回", dividend_reinvestment: "红利再投资", transfer: "份额转让 / 类别转换", adjustment: "数据更正", multiple: "多笔交易" };
export const missingReasons: Record<string, string> = { redeemed: "已确认全部赎回", omitted: "持仓表漏列 / 数据更正", account_change: "账户或份额类别调整", other: "其他原因" };
export type ReviewForm = { kind: string; day: string; notes: string; reason: string; createMatter: boolean; documentId: string; units: string; amount: string; businessRef: string };
export type DirtyFields = Partial<Record<keyof ReviewForm, boolean>>;
// Keep the original decimal precision; converting through Number can round large balances.
export function shareAmount(value: string | null) {
  if (value === null) return "未知";
  const [whole, decimals = ""] = value.split(".");
  const tail = decimals.replace(/0+$/, "");
  return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (tail ? `.${tail}` : "");
}
export function recognizedFields(change: PositionChange) {
  const records = change.documents.flatMap(doc => doc.recognized);
  // Several recognized rows may represent several trades; do not collapse them to one trade.
  return records.length === 1 ? records[0] : undefined;
}
export function initialReview(change: PositionChange): ReviewForm {
  const facts = change.transaction_details;
  const matter = change.matters?.length === 1 ? change.matters[0] : undefined;
  const documentId = facts?.document_id || (change.documents.length === 1 ? change.documents[0].document_id : "") || "";
  const selected = change.documents.find(doc => doc.document_id === documentId);
  const recognized = selected ? (selected.recognized.length === 1 ? selected.recognized[0] : undefined) : recognizedFields(change);
  return { documentId, units: facts?.confirmed_shares ?? recognized?.units ?? matter?.confirmed_shares ?? "", amount: facts?.confirmed_amount ?? recognized?.amount ?? matter?.confirmed_amount ?? "", businessRef: facts?.business_ref || recognized?.business_ref || "", kind: change.business_type || recognized?.business_type || "", day: change.confirmation_date || recognized?.confirmation_date || "", notes: change.notes, reason: change.missing_reason || "", createMatter: false };
}
export function mergeRecognition(form: ReviewForm, dirty: DirtyFields, change: PositionChange): ReviewForm {
  const next = initialReview(change);
  const merged = { ...form };
  for (const key of ["kind", "day", "documentId", "units", "amount", "businessRef"] as const) merged[key] = dirty[key] ? form[key] : next[key];
  return merged;
}
export function factSummary(change: PositionChange) {
  if (change.status === "completed" && change.missing_reason === "redeemed" && change.business_type === "redemption") {
    return `已核实全部赎回${change.confirmation_date ? `（${change.confirmation_date}）` : ""}；原持仓快照 ${shareAmount(change.before.units)} 份（${change.before.date}）保留备查。`;
  }
  return change.change_kind === "missing"
    ? `${change.after.date} 持仓表未列示该投资者；最后已知份额为 ${shareAmount(change.before.units)} 份（${change.before.date}）。当前余额及变化份额待核实。`
    : `${change.before.date} 至 ${change.after.date}，持仓由 ${shareAmount(change.before.units)} 份变为 ${shareAmount(change.after.units)} 份，净变化 ${shareAmount(change.delta)} 份。`;
}
export function completionReady(change: PositionChange, form: ReviewForm) {
  if (!change.documents.length) return false;
  if (change.change_kind === "missing" && !form.reason) return false;
  const nonTransaction = change.change_kind === "missing" && ["omitted", "account_change", "other"].includes(form.reason) && !form.kind;
  if (form.reason === "redeemed" && form.kind !== "redemption") return false;
  if (isSingleTrade(form.kind)) {
    if (!change.documents.some(doc => doc.document_id === form.documentId)) return false;
    if (!/^\d+(?:\.\d{1,6})?$/.test(form.units) || !/[1-9]/.test(form.units)) return false;
    if (!/^\d+(?:\.\d{1,6})?$/.test(form.amount)) return false;
  }
  return nonTransaction || Boolean(form.kind && (form.day || form.kind === "multiple"));
}

// The suggested date is not a transaction fact when no transaction is identified.
export function reviewConfirmationDate(change: PositionChange, form: ReviewForm) {
  return change.change_kind === "missing" && !form.kind ? null : form.day || null;
}

export function isSingleTrade(kind: string) { return ["subscription", "purchase", "redemption"].includes(kind); }
export function tradePayload(form: ReviewForm) {
  return isSingleTrade(form.kind) ? { document_id: form.documentId || null, confirmed_shares: form.units || null,
    confirmed_amount: form.amount || null, business_ref: form.businessRef.trim() } : null;
}
