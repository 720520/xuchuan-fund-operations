export const ranges = ["近一周", "近一月", "近三月", "今年以来", "成立以来", "自定义"] as const;
export type RangeName = typeof ranges[number];

// Compute ISO calendar dates in UTC so local time and DST never shift the selected day.
export function rangeStart(range: RangeName, cutoff: string, custom: string): string {
  if (range === "自定义") return custom;
  if (range === "成立以来" || !cutoff) return "";
  const d = new Date(cutoff + "T00:00:00Z");
  if (range === "今年以来") return cutoff.slice(0, 4) + "-01-01";
  if (range === "近一周") d.setUTCDate(d.getUTCDate() - 7);
  else {
    const day = d.getUTCDate();
    d.setUTCDate(1);
    d.setUTCMonth(d.getUTCMonth() - (range === "近一月" ? 1 : 3));
    const last = new Date(d);
    last.setUTCMonth(last.getUTCMonth() + 1, 0);
    d.setUTCDate(Math.min(day, last.getUTCDate()));
  }
  return d.toISOString().slice(0, 10);
}
