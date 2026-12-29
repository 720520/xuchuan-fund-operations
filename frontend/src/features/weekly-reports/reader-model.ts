import type { EditionItem } from "./publication-model";

export type ReportCell = { share: string; key: string };

// Walk only the cells printed by this layout, in the order in which they appear.
export function reviewQueue(items: Pick<EditionItem, "share_id" | "metrics">[], cells: ReportCell[], active: ReportCell) {
  const byShare = new Map(items.map(item => [item.share_id, item.metrics]));
  const position = cells.findIndex(c => c.share === active.share && c.key === active.key);
  const ordered = [...cells.slice(position + 1), ...cells.slice(0, position + 1)];
  const waiting = ordered.filter(c => byShare.get(c.share)?.[c.key]?.review_status === "pending_review");
  const next = waiting.find(c => c.share !== active.share || c.key !== active.key);
  return { count: waiting.length, next };
}
