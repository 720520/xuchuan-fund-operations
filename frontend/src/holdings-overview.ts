import type { ValuationAccount, ValuationHolding, ValuationSummary } from "./valuation";

export type HoldingKind = "security" | "future" | "option" | "funds" | "other";
export type OverviewProduct = {
  id: string; code: string; name: string; currency: string;
  status: "ready" | "conflict" | "needs_review" | "missing";
  snapshot: null | { id: string; date: string; summary: ValuationSummary; holdings: ValuationHolding[]; accounts: ValuationAccount[] };
};
export type HoldingsOverview = { date: string | null; scope: "manager" | "authorized_products"; products: OverviewProduct[] };
export type HoldingRow = ValuationHolding & { product: OverviewProduct; directionInferred?: boolean };
export type HoldingGroup = { key: string; name: string; code: string; category: string; direction: string | null;
  quantity: number | null; amount: number | null; gain: number | null; rows: HoldingRow[] };
export const kindLabels: Record<HoldingKind, string> = { security: "证券", future: "期货", option: "期权", funds: "资金科目", other: "其他" };
export const coverageLabels: Record<OverviewProduct["status"], string> = { ready: "有效明细", missing: "缺估值明细", conflict: "版本冲突", needs_review: "待核对" };
export const shortProduct = (p: OverviewProduct) => p.name.replace(/私募证券投资基金$/, "");
export const numeric = (n: string | number | null | undefined) => n == null || n === "" || !Number.isFinite(Number(n)) ? null : Number(n);
export function total(values: (string | number | null | undefined)[]): number | null {
  // Sum decimal source values exactly; convert only the final chart/display value.
  let sum = 0n, scale = 0;
  for (const value of values) {
    if (numeric(value) === null) return null;
    const match = /^([+-]?)(\d+)(?:\.(\d*))?(?:e([+-]?\d+))?$/i.exec(String(value));
    if (!match) return null;
    const [, sign, whole, fraction = "", exponent = "0"] = match;
    let digits = BigInt(whole + fraction) * (sign === "-" ? -1n : 1n);
    let places = fraction.length - Number(exponent);
    if (places < 0) { digits *= 10n ** BigInt(-places); places = 0; }
    const nextScale = Math.max(scale, places);
    sum = sum * 10n ** BigInt(nextScale - scale) + digits * 10n ** BigInt(nextScale - places);
    scale = nextScale;
  }
  return numeric(`${sum}e-${scale}`);
}
export function holdingKind(h: Pick<ValuationHolding, "category">): HoldingKind {
  if (["股票", "公募基金/ETF", "私募基金", "债券"].includes(h.category)) return "security";
  return h.category === "期货" ? "future" : h.category === "期权" ? "option" : h.category === "资金科目" ? "funds" : "other";
}
export function holdingRows(products: OverviewProduct[]): HoldingRow[] {
  return products.flatMap(product => (product.snapshot?.holdings || []).map(h => {
    const inferred = h.category === "期权" && !h.direction
      ? h.account_group.includes("权利仓") ? "买方" : h.account_group.includes("义务仓") ? "卖方" : null : null;
    return { ...h, product, direction: h.direction || inferred, directionInferred: Boolean(inferred) };
  }));
}
export function fundingRows(products: OverviewProduct[]): HoldingRow[] {
  return products.flatMap(product => (product.snapshot?.accounts || []).map(h => ({ ...h, product,
    category: "资金科目", direction: null, account_group: h.name, amount_basis: "一级科目余额" })));
}
export function aggregateHoldings(rows: HoldingRow[], byProduct = false): HoldingGroup[] {
  const groups = new Map<string, HoldingRow[]>();
  rows.forEach(h => {
    const code = h.code.split(".").at(-1)!;
    const key = JSON.stringify([byProduct ? h.product.id : null, byProduct ? h.code : code, h.category,
      h.direction, h.currency, h.product.currency]);
    groups.set(key, [...(groups.get(key) || []), h]);
  });
  return [...groups].map(([key, items]) => ({ key, name: items[0].name, code: items[0].code.split(".").at(-1)!,
    category: items[0].category, direction: items[0].direction, quantity: total(items.map(h => h.quantity)),
    amount: total(items.map(h => h.market_value)), gain: total(items.map(h => h.valuation_gain)), rows: items,
  })).sort((a, b) => Math.abs(b.amount ?? 0) - Math.abs(a.amount ?? 0));
}
export function portfolioStats(products: OverviewProduct[]) {
  const covered = products.filter(p => p.snapshot), rows = holdingRows(covered);
  // An empty category in a valid snapshot is zero; absent snapshots are unknown.
  const sum = (items: HoldingRow[], absolute = false) => covered.length ? total(items.map(h => {
    const value = numeric(h.market_value); return value === null ? null : absolute ? Math.abs(value) : value;
  })) : null;
  const securities = rows.filter(h => holdingKind(h) === "security"), futures = rows.filter(h => holdingKind(h) === "future"), options = rows.filter(h => holdingKind(h) === "option");
  return { covered, rows, securities, futures, options, net: covered.length ? total(covered.map(p => p.snapshot!.summary.net_assets)) : null,
    security: sum(securities), future: sum(futures, true), long: sum(futures.filter(h => h.direction === "买方"), true),
    short: sum(futures.filter(h => h.direction === "卖方"), true), buy: sum(options.filter(h => h.direction === "买方"), true),
    sell: sum(options.filter(h => h.direction === "卖方"), true), unknownDirections: [...futures, ...options].filter(h => !h.direction).length };
}
