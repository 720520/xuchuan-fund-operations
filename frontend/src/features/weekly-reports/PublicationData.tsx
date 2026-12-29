import { Fragment, useState } from "react";
import { Check, ChevronDown, ChevronRight, CircleAlert } from "lucide-react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useResource } from "../../api";
import type { ChartMode, DataDetail, DataRow, Profile } from "./publication-model";
import type { DisplayValue } from "./types";

const columns = [
  ["unit_nav", "单位净值"], ["accumulated_nav", "累计净值"], ["since", "区间收益"],
  ["annualized", "年化收益"], ["drawdown_since", "最大回撤"], ["sharpe", "夏普比率"],
] as const;
const value = (metric?: DisplayValue | null) => metric?.raw == null ? "—" : metric.display;
const chartTypes = { nav: "累计净值", compare: "产品与基准", excess: "超额收益" };
const iso = (ms: number) => new Date(ms).toISOString().slice(0, 10);

function DataChart({ item }: { item: DataDetail }) {
  const [mode, setMode] = useState<ChartMode>("nav");
  const nav = mode === "nav";
  const points = nav
    ? item.chart_points.map((p) => ({ date: Date.parse(p.date), fund: p.value == null ? null : Number(p.value) }))
    : item.comparison.map((p) => ({
        date: Date.parse(p.date), fund: Number(mode === "excess" ? p.excess : p.fund), index: Number(p.index),
      }));
  const format = (n: number) => nav ? n.toFixed(4) : n.toFixed(2) + "%";
  return (
    <div className="pd-trend">
      <div className="pd-switch">
        {(Object.keys(chartTypes) as ChartMode[]).map((k) => (k === "nav" || !!item.comparison.length) && (
          <button key={k} aria-pressed={mode === k} onClick={() => setMode(k)}>{chartTypes[k]}</button>
        ))}
      </div>
      {mode === "compare" && (
        <small className="pd-chart-label"><span>━ 产品收益</span><span>┄ {item.benchmark_name}</span></small>
      )}
      {points.some((p) => p.fund != null) ? (
        <ResponsiveContainer width="100%" height={190} minWidth={0}>
          <LineChart data={points} margin={{ top: 10, bottom: 0, right: 28, left: 0 }}>
            <CartesianGrid stroke="var(--border)" vertical={false} />
            <XAxis type="number" scale="time" dataKey="date" domain={["dataMin", "dataMax"]}
              tickFormatter={iso} minTickGap={28} tickLine={false} axisLine={false} fontSize={11} />
            <YAxis width={68} domain={["auto", "auto"]} tickFormatter={format} axisLine={false} tickLine={false} fontSize={11} />
            <Tooltip labelFormatter={(ms) => iso(Number(ms))} formatter={(n) => format(Number(n))} />
            <Line dataKey="fund" name={mode === "compare" ? "产品收益" : chartTypes[mode]} stroke="var(--primary)"
              isAnimationActive={false} strokeWidth={2} dot={points.length < 8} />
            {mode === "compare" && <Line dataKey="index" name={item.benchmark_name} stroke="#3b739b"
              isAnimationActive={false} strokeWidth={2} dot={points.length < 8} strokeDasharray="5 3" />}
          </LineChart>
        </ResponsiveContainer>
      ) : <p>区间内暂无可用的累计净值。</p>}
    </div>
  );
}

function DataEvidence({ path, revision, inspect, configure, canWrite, custom, preview }: {
  path: string; revision: number; inspect: () => void; configure: () => void;
  canWrite: boolean; custom: boolean; preview?: () => void;
}) {
  const result = useResource<{ items: DataDetail[] }>(path, revision);
  const item = result.data?.items[0];
  if (!item) return <p role="status">{result.error || "正在读取曲线与计算依据…"}</p>;
  const { metrics, method, levels } = item;
  return (
    <div className="pd-evidence">
      <DataChart item={item} />
      <div>
        <strong>计算依据</strong>
        {method.basis && <p>{method.basis} · {method.frequency} · 无风险年利率 {method.risk_free}%
          {method.observations && " · " + method.observations + " 个净值周"}</p>}
        {levels && metrics.since.raw != null && (
          <p>期末复权值 {Number(levels[1]).toFixed(6)} ÷ 期初复权值 {Number(levels[0]).toFixed(6)} − 1 = {value(metrics.since)}</p>
        )}
        <p>资产净值 {value(metrics.net_assets)}　总份额 {value(metrics.total_shares)}</p>
        <p>年化波动 {value(metrics.volatility)}　卡玛比率 {value(metrics.calmar)}</p>
        {item.benchmark_name && <p>{item.benchmark_name} {value(item.benchmark)}　超额收益 {value(item.excess)}</p>}
        {metrics.annualized.display === "未满一年" && <p>区间未满一年，按当前规则暂不展示年化收益。</p>}
        {item.issues.map((msg) => <p key={msg} className="pd-warn">{msg}</p>)}
        <div className="pd-switch">
          <button onClick={preview || inspect}>{preview ? "核对指标" : custom ? "核对原始净值" : "指标管理 / 数据核对"}</button>
          {canWrite && <button onClick={configure}>份额资料</button>}
        </div>
      </div>
    </div>
  );
}

export function PublicationData({ rows, path, revision, profiles, selected, choose, inspect, configure,
  canWrite, custom, only, expanded, expand, blocked }: {
  rows: DataRow[];
  path: string;
  revision: number;
  profiles: Profile[];
  selected: string[];
  choose: (ids: string[]) => void;
  inspect: (row: DataRow, key?: string) => void;
  configure: (id: string) => void;
  only: (profile: Profile, key?: string) => void;
  expanded: string;
  expand: (id: string) => void;
  blocked: boolean;
  canWrite: boolean;
  custom: boolean;
}) {
  const byId = new Map(profiles.map((p) => [p.share_id, p]));
  const available = rows.map((row) => row.share_id).filter((id) => byId.has(id));
  const all = selected.length === available.length && selected.length > 0;
  return (
    <div className="pd-table-wrap">
      <table className="pd-data">
        <thead><tr>
          {canWrite && <th className="pd-pick"><input type="checkbox" aria-label="全选可出表份额" checked={all}
            ref={(node) => { if (node) node.indeterminate = !all && selected.length > 0; }}
            disabled={!available.length} onChange={() => choose(all ? [] : available)} /></th>}
          <th>产品 / 份额</th>
          {columns.map(([key, title]) => <th key={key}>{title}</th>)}
          {canWrite && <th>操作</th>}
        </tr></thead>
        <tbody>
          {rows.map((row) => {
            const id = row.share_id, profile = byId.get(id), open = expanded === id;
            const name = (profile?.alias || row.name) + " · " + row.share;
            const alert = !profile && canWrite ? "未配置" : profile?.basis === "pending" ? "待核定" :
              row.issues.length ? (row.issues[0].startsWith("等待") ? "待补净值" : "待核对") : "";
            return (
              <Fragment key={id}>
                <tr className={open ? "pd-open" : ""}>
                  {canWrite && <td className="pd-pick"><input type="checkbox" aria-label={"选择 " + name}
                    checked={selected.includes(id)} disabled={!profile} onChange={(e) => choose(
                      e.target.checked ? [...selected, id] : selected.filter((k) => k !== id)
                    )} /></td>}
                  <td className="pd-product">
                    <button aria-expanded={open} title={row.name + " · 查看净值曲线和计算依据"}
                      onClick={() => expand(open ? "" : id)}>
                      {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                      <span>{name}</span>
                    </button>
                    <small>
                      {row.actual_start ? row.actual_start + " 至 " + row.nav_date :
                        row.nav_date ? "净值日 " + row.nav_date : "暂无有效净值"}
                      {alert && <span title={row.issues.join(" / ")}><CircleAlert size={12} />{alert}</span>}
                    </small>
                  </td>
                  {columns.map(([key, title]) => {
                    const metric = row.metrics[key];
                    const ready = canWrite && profile && profile.basis !== "pending";
                    const source = key === "unit_nav" || key === "accumulated_nav";
                    const verified = metric.review_status === "verified";
                    const rejected = metric.review_status === "rejected";
                    const display = rejected ? "已退回" : value(metric);
                    const content = <>{verified && <Check size={13} aria-label="已核对" />}{display}</>;
                    return <td key={key} data-label={title} title={verified ? "已核对 · " + display : metric.display}
                      data-review={metric.review_status} className={key === "since" ? "pd-return" : ""}>
                      {ready || source ? (
                        <button className="pd-number" aria-label={"核对 " + name + " " + title + " " + display + (verified ? " 已核对" : "")}
                          disabled={ready && blocked} onClick={() => ready ? only(profile, key) : inspect(row, key)}>
                          {content}
                        </button>
                      ) : content}
                    </td>;
                  })}
                  {canWrite && <td className="pd-row-action">
                    {!profile || profile.basis === "pending" ? (
                      <button onClick={() => configure(id)}>设置份额</button>
                    ) : <button disabled={blocked} onClick={() => only(profile)}>预览单品</button>}
                  </td>}
                </tr>
                {open && <tr><td className="pd-expanded" colSpan={columns.length + (canWrite ? 3 : 1)}>
                  <DataEvidence path={path + "&share_id=" + encodeURIComponent(id)} revision={revision}
                    preview={canWrite && profile && profile.basis !== "pending" && !blocked ? () => only(profile) : undefined}
                    inspect={() => inspect(row)} configure={() => configure(id)} canWrite={canWrite} custom={custom} />
                </td></tr>}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
