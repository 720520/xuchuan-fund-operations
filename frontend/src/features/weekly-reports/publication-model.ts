import type { DisplayValue, PreviewSnapshot } from "./types";

export const layouts = { classic: "标准单品", summary: "多产品综合", focus: "特色单品", management: "管理层概览" };
export const periods = { weekly: "周报", monthly: "月报", quarterly: "季报", annual: "年报" };
export type Layout = keyof typeof layouts;
export type Period = keyof typeof periods;
export type ChartMode = "nav" | "compare" | "excess";
export type Profile = {
  product_id: string;
  share_id: string;
  alias: string;
  layout: "classic" | "focus";
  active: boolean;
  highlight: boolean;
  category: string;
  volatility: string;
  risk: string;
  custodian: string;
  opening: string;
  term: string;
  lock: string;
  fees: string;
  investor_fees: string;
  incentive: string;
  universe: string;
  confirmation: string;
  strategy: string;
  positioning: string;
  analysis: string;
  selection: string;
  notice: string;
  basis: "pending" | "unit" | "reinvest";
  basis_note: string;
  weekly_method?: {
    windows: "weeks" | "calendar";
    risk_free: string;
    early_annual: boolean;
    provisional: boolean;
  };
  start: string | null;
  calendar: "domestic" | "exact";
  splits: Record<string, string>;
  dividends: Record<string, string>;
  benchmark: { index_id: string; percent: string }[];
  benchmark_name: string;
  chart: ChartMode;
};
export const blankProfile = (product_id: string, share_id: string): Profile => ({
  product_id,
  share_id,
  alias: "",
  layout: "classic",
  active: true,
  highlight: true,
  category: "",
  volatility: "",
  risk: "",
  custodian: "",
  opening: "",
  term: "",
  lock: "",
  fees: "",
  investor_fees: "",
  incentive: "",
  universe: "",
  confirmation: "",
  strategy: "",
  positioning: "",
  analysis: "",
  selection: "",
  notice: "",
  basis: "pending",
  basis_note: "",
  start: null,
  calendar: "domestic",
  splits: {},
  dividends: {},
  benchmark: [],
  benchmark_name: "",
  chart: "nav",
});
export type Plan = {
  brand: string;
  logo: string;
  primary: string;
  accent: string;
  intro: string;
  disclaimer: string;
  profiles: Profile[];
  frequency: "daily" | "weekly" | "monthly";
  risk_free: string;
  short_annual: boolean;
  enabled: boolean;
  weekday: number;
  clock: string;
  summary: boolean;
  singles: boolean;
  oversight: boolean;
  font: "sans" | "serif";
};
export type Series = { date: string; fund: string; index: string; excess: string }[];
export type DataRow = {
  product_id: string;
  share_id: string;
  name: string;
  share: string;
  nav_date: string | null;
  actual_start: string | null;
  metrics: Record<string, DisplayValue>;
  issues: string[];
};
export type DataDetail = DataRow & {
  method: { basis?: string; frequency?: string; risk_free?: string; observations?: number };
  levels: [string, string] | null;
  benchmark_name: string;
  benchmark: DisplayValue | null;
  excess: DisplayValue | null;
  chart_points: PreviewSnapshot["chart_points"];
  comparison: Series;
};
export type EditionItem = Pick<
  PreviewSnapshot,
  "product" | "report_date" | "nav_date" | "metrics" | "benchmark" | "monthly" | "chart_points"
> & {
  share_id: string;
  actual_start?: string | null;
  profile: Profile;
  method?: { start: string; basis: string; frequency: string; risk_free: string; policy: string };
  comparison: Series;
  benchmark_name: string;
  excess: Record<string, DisplayValue>;
  fingerprint: string;
};
export type Edition = Pick<Plan, "brand" | "logo" | "primary" | "accent" | "intro" | "disclaimer" | "font"> & {
  manager: string;
  layout: Layout;
  items: EditionItem[];
  period: Period;
  period_label: string;
  start_date?: string;
  waits: string[];
  issues: string[];
  sample?: boolean;
};
export type PlanData = {
  revision: number;
  config: Plan;
  admin: boolean;
  next_at: string | null;
  versions: { revision: number; created_at: string }[];
  indices: { id: string; name: string; source: string; created_at: string }[];
};
export type Job = {
  id: string;
  title: string;
  layout: Layout;
  report_date: string;
  start_date?: string | null;
  period: Period;
  state: string;
  message: string;
  attempts: number;
  batch_id: string;
  created_at: string;
  shares: string[];
  review_note?: string;
  reviewed_at?: string;
  source_changed?: boolean;
  snapshot?: PreviewSnapshot;
  plan_revision: number;
};
