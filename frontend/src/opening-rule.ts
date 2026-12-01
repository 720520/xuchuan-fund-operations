import type { FixedOpeningRule } from "./api";
export const weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
export function shanghaiToday(now = new Date()) {
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit" }).format(now);
}
export function openingRuleLabel(rule?: FixedOpeningRule) {
  if (!rule || !rule.mode || rule.mode === "none") return "暂未设置";
  if (rule.mode === "manual") return "按临时开放通知";
  const day = rule.month_end ? "月末" : `${rule.day} 日`;
  if (rule.mode === "weekly") return `每${rule.weekdays.map(day => weekdays[day]).join("、")}`;
  if (rule.mode === "monthly") return `每月 ${day}`;
  if (rule.mode === "quarterly") return `每季度第 ${rule.quarter_month} 个月 · ${day}`;
  if (rule.mode === "monthly_nth_weekday") return `每月第 ${rule.nth} 个${weekdays[rule.weekdays[0]]}`;
  return `每季度第 ${rule.quarter_month} 个月 · 前 ${rule.business_days} 个交易日`;
}
export type OpeningOccurrence = { date: string; nominal_dates: string[]; rule_version_id?: string; temporary?: boolean };
export function openingDateLabel(item: OpeningOccurrence) {
  const shifted = item.nominal_dates.filter(day => day !== item.date);
  return `${item.date}${item.temporary ? " · 临时开放" : shifted.length ? ` · 由 ${shifted.join("、")} 顺延` : ""}`;
}
export type OpeningSchedule = { items: OpeningOccurrence[]; notices: string[]; settings_version_id: string | null; calendar_version: string };
