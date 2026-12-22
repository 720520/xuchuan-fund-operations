// Frozen server observations and separately editable prose.
import type { MetricDetails } from "./metric-types";
export type DisplayValue = MetricDetails & { raw: string | null; display: string; status: "demo" | "unavailable" | "observed" | "verified"; reason?: string | null };
export type PreviewSnapshot = {
  publication?: import("./publication-model").Edition;
  benchmark_name?: string;
  method?: {frequency:string;basis:string};
  schema_version: "weekly-preview/1" | "weekly-draft/1";
  data_status: "layout_demo" | "unverified_draft";
  template: "standard" | "monthly";
  product: { name: string; short_name: string; code: string; share_label: string; inception_date: string; strategy: string };
  report_date: string;
  nav_date: string | null;
  notice: string;
  metrics: Record<string, DisplayValue>;
  benchmark: Record<string, DisplayValue>;
  chart_title: string;
  chart_points: { date: string; value: string | null }[];
  monthly: { year: number; months: (DisplayValue | null)[]; total: DisplayValue }[];
  strategy_text: string;
  feature_text?: string | null;
  terms: { left_label: string; left_value: string; right_label: string; right_value: string }[];
  provenance: Record<string, string>;
  editorial?: EditorialContent;
  brand_name?: string;
  warnings?: string[];
  saved_revision?: number;
};
export type SectionKey = "information" | "performance" | "monthly" | "chart" | "strategy" | "terms";
export const reportSections: { key: SectionKey; label: string }[] = [
  { key: "information", label: "产品信息" }, { key: "performance", label: "收益指标" },
  { key: "monthly", label: "月度收益" }, { key: "chart", label: "业绩曲线" },
  { key: "strategy", label: "策略介绍" }, { key: "terms", label: "产品要素" },
];
export type EditorialContent = {
  layout_mode?: "template" | "canvas"; canvas?: import("./canvas-model").CanvasLayout | null;
  title: string; template: "standard" | "monthly"; strategy_text: string; feature_text: string;
  terms: PreviewSnapshot["terms"]; section_order: SectionKey[]; hidden_sections: SectionKey[];
};
export type ReportDraft = {
  id: string; product_id: string; share_id: string; report_date: string; revision: number;
  latest_revision: number; content: EditorialContent; snapshot: PreviewSnapshot; source_changed: boolean; created_at: string;
};
export type ReportList = { total: number; items: { id: string; title: string; report_date: string; revision: number; updated_at: string }[] };
export type ReportExport = { id: string; revision: number; files: Record<"png" | "jpg" | "pdf", string>
};

declare global {
  interface Window {
    __REPORT_INPUT__?: PreviewSnapshot;
    __REPORT_READY__?: boolean;
    __REPORT_ERROR__?: string;
  }
}
