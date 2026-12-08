export type ValuationSummary = {
  assets: string; liabilities: string; net_assets: string; total_shares: string;
  unit_nav: string; accumulated_nav: string; daily_return: string | null;
};
export type ValuationAccount = {
  code: string; name: string; level: number; row: number; currency: string; status: string;
  quantity: string | null; cost: string | null; unit_cost: string | null; price: string | null;
  market_value: string | null; weight: string | null; valuation_gain: string | null; is_leaf: boolean;
};
export type ValuationHolding = ValuationAccount & { category: string; direction: string | null; account_group: string; amount_basis: string };
export type ValuationDates = { items: { date: string; status: string; revision: number; snapshot_id: string | null; summary: ValuationSummary | null }[]; next_before: string | null };
export type ValuationDetail = {
  product_id: string; date: string; status: string; revision: number; snapshot_id: string; active_snapshot_id: string | null; valid: boolean;
  payload: {
    product_name: string; product_code: string; valuation_date: string; sheet: string;
    summary: ValuationSummary; summary_rows: Record<string, number>;
    summary_derivations?: { liabilities?: { value: string; reason: string } };
    accounts: ValuationAccount[]; holdings: ValuationHolding[];
    classes: { code: string; name: string; net_assets: string; total_shares: string; unit_nav?: string; rows: Record<string, number> }[];
    checks: { key: string; label: string; status: string; difference?: string | null; count?: number; errors?: { code: string; row: number; reason?: string; difference?: string }[]; derived_zero_rows?: number[] }[];
  };
  versions: { id: string; valid: boolean; created_at: string; summary: ValuationSummary; holdings_count: number }[];
  primary_document_id: string;
  source_parse_status?: string | null;
  sources: { id: string; filename: string; received_at: string; can_download: boolean; mail_ids: string[] }[];
  nav_check: { status: string; message: string; fields: { field: string; valuation: string | null; nav: string | null; difference: string | null; status: string }[] };
  comparison: { status: string; message?: string; before_date?: string; after_date?: string; net_assets_change?: string; shares_change?: string;
    holdings?: { code: string; name: string; category: string; direction: string | null; before: string | null; after: string | null; kind: string }[];
    accounts?: { code: string; name: string; before: string | null; after: string | null; difference: string | null }[] };
};

export function valuationPage(holdings: ValuationHolding[], category: string, page: number, pageSize = 15) {
  const filtered = holdings.filter(h => category === "全部" || h.category === category);
  const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const index = Math.max(0, Math.min(page, pages - 1));
  return { total: filtered.length, pages, index, items: filtered.slice(index * pageSize, (index + 1) * pageSize) };
}

export function valuationAmount(value: string | number | null | undefined, scale = 10000, sign = false) {
  if (value == null || value === "") return "—";
  const amount = Number(value) / scale;
  return Number.isFinite(amount) ? `${sign && amount > 0 ? "+" : ""}${amount.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : "—";
}
