import type { InvestorShareLedger, InvestorShareEvent } from "./api";

export type Position = InvestorShareLedger["positions"][number];
const sourceLabels: Record<Position["current_source"], string> = {
  snapshot: "托管快照",
  event_balance: "已确认业务余额",
  snapshot_plus_events: "托管快照加后续已确认变动",
  event_balance_plus_events: "业务余额加后续已确认变动",
  unconfirmed: "缺少完整余额依据",
};

/** Only confirmed exits or an undisputed zero balance leave the active list. */
export function positionHasNoShares(position: Position) {
  if (position.reviewed_exit) return true;
  const units = positionPresentation(position).units;
  const isZero = (value: string) => /^-?0+(?:\.0+)?$/.test(value);
  return units !== null && isZero(units)
    && (position.difference === null || isZero(position.difference));
}

export function positionPresentation(position: Position, latestDate = "") {
  if (position.reviewed_exit) {
    return {
      units: "0.000000", date: position.reviewed_exit.confirmation_date,
      source: "全部赎回核对结论", attention: false, status: "已确认全部赎回",
      reconciliation: `原持仓快照保留：${position.latest_snapshot_units ?? "未知"} 份（${position.snapshot_as_of_date ?? "日期未知"}）。`,
    };
  }
  const known = position.current_units !== null && position.current_source !== "unconfirmed";
  const historical = known && Boolean(latestDate && position.current_as_of_date && position.current_as_of_date < latestDate);
  const different = position.difference !== null && Number(position.difference) !== 0;
  return {
    units: known ? position.current_units : null,
    date: known ? position.current_as_of_date : null,
    source: sourceLabels[position.current_source],
    attention: !known || historical || different,
    status: !known ? "余额待核实" : different ? "存在差异" : historical ? "历史余额 · 待核实" : "有余额依据",
    reconciliation: position.difference === null
      ? "暂无同日确认后余额可与托管快照比较，尚不能判定一致。"
      : different ? `同日托管快照与确认后余额相差 ${position.difference} 份，请核对。`
        : "同日托管快照与确认后余额一致。",
  };
}

export function positionEvidence(ledger: InvestorShareLedger, position: Position) {
  const superseded = new Set(ledger.events.filter(event => event.status !== "void").map(event => event.supersedes_event_id));
  const matching = (item: { product_id: string; share_id: string | null }) => item.product_id === position.product_id && item.share_id === position.share_id;
  const eventDate = (event: InvestorShareEvent) => event.effective_date || event.confirmation_date || event.application_date || "";
  const event = ledger.events.filter(item => matching(item) && item.status === "confirmed" && !superseded.has(item.id))
    .sort((a, b) => eventDate(b).localeCompare(eventDate(a)) || b.created_at.localeCompare(a.created_at) || b.id.localeCompare(a.id))[0];
  // The API returns snapshots in deterministic date/creation/ID descending order.
  const snapshot = ledger.snapshots.find(matching);
  return { event, snapshot };
}

/** Exact six-decimal addition; missing or overlapping balances are never zero-filled. */
export function productPositionComparison(rows: { investorId: string; position: Position }[], total?: { valuation_date: string; total_shares: string | null } | null) {
  if (!total?.total_shares) return null;
  const current = rows.map(row => ({ ...row, display: positionPresentation(row.position) }))
    .filter(row => row.display.date === total.valuation_date && row.display.units !== null);
  if (!current.length) return null;
  const groups = new Map<string, Set<string | null>>();
  for (const row of current) {
    const classes = groups.get(row.investorId) || new Set();
    classes.add(row.position.share_id === null || ["总", "总份额"].includes(row.position.share_name || "") ? null : row.position.share_id); groups.set(row.investorId, classes);
  }
  // A combined position and class positions for the same investor would double count.
  if ([...groups.values()].some(classes => classes.has(null) && classes.size > 1)) return null;
  const scaled = (value: string) => {
    const match = /^(-?)(\d+)(?:\.(\d{1,6}))?$/.exec(value);
    return match ? (match[1] ? -1n : 1n) * (BigInt(match[2]) * 1000000n + BigInt((match[3] || "").padEnd(6, "0"))) : null;
  };
  const target = scaled(total.total_shares);
  const values = current.map(row => scaled(row.display.units!));
  if (target === null || values.some(value => value === null)) return null;
  const sum = values.reduce<bigint>((sum, value) => sum + value!, 0n);
  const decimal = (value: bigint) => `${value < 0n ? "-" : ""}${(value < 0n ? -value : value) / 1000000n}.${String((value < 0n ? -value : value) % 1000000n).padStart(6, "0")}`;
  return { date: total.valuation_date, count: current.length, sum: decimal(sum), total: total.total_shares, difference: decimal(sum - target), matches: sum === target, omitted: rows.length - current.length };
}
