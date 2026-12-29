import { useEffect, useRef, useState } from "react";
import {
  ChartNoAxesCombined,
  LayoutTemplate,
  RefreshCw,
  Settings2,
  TableProperties,
} from "lucide-react";
import { api, post, put, downloadFile, useResource, timestamp, type Product } from "../../api";
import type { MetricScope } from "./metric-types";
import type { PreviewSnapshot } from "./types";
import { createReportId } from "./canvas-model";
import {
  layouts,
  periods,
  type DataRow,
  type Period,
  type Plan,
  type Profile,
  type Job,
  type Layout,
  type PlanData,
} from "./publication-model";
import { BrandSettings, ProfileSettings, profileFromProduct } from "./PublicationSettings";
import { PublicationReader } from "./PublicationReader";
import { PublicationData } from "./PublicationData";
import { ranges, rangeStart, type RangeName } from "./report-range";
import "./desk.css";

const labels: Record<string, string> = {
  queued: "已排队",
  rendering: "生成中",
  waiting: "等待净值",
  ready: "待复核",
  failed: "生成失败",
  approved: "已复核",
  rejected: "已退回",
};
const files = ["pdf", "png", "jpg"] as const;
const tabs = ["报表数据", "报表记录", "报表设置"] as const;
const sections = ["份额资料", "指标与基准", "品牌与计划"] as const;
const symbols = [ChartNoAxesCombined, TableProperties, Settings2];
const ready = (job: Job) => ["approved", "rejected", "ready"].includes(job.state);
const waiting = (job: Job) => ["queued", "rendering", "waiting"].includes(job.state);
export function PublicationDesk({
  managerId,
  products,
  canWrite,
  canDownload,
  openLegacy,
  inspectMetric,
  metricRevision,
  changed,
}: {
  managerId: string;
  products: Product[];
  canWrite: boolean;
  canDownload: boolean;
  openLegacy: () => void;
  inspectMetric: (scope: MetricScope) => void;
  metricRevision: number;
  changed: () => void;
}) {
  const base = "/managers/" + managerId;
  const [tab, go] = useState<(typeof tabs)[number]>(tabs[0]);
  const [section, setSection] = useState<(typeof sections)[number]>(sections[0]);
  const [settingShare, setSettingShare] = useState("");
  const [tick, refresh] = useState(0),
    [poll, reload] = useState(0),
    [offset, page] = useState(0);
  const config = useResource<PlanData>(canWrite ? base + "/publication-plan" : null, tick);
  const history = useResource<{ items: Job[]; total: number }>(
    base + "/publications?limit=52&offset=" + offset,
    poll,
  );
  const [editing, setEditing] = useState<{ revision: number; plan: Plan } | null>(null);
  const data = config.data,
    plan = editing?.plan || data?.config;
  const [feedback, note] = useState(""),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  const [day, date] = useState(() =>
    new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai" }).format(new Date()),
  );
  const [period, setPeriod] = useState<Period>("weekly");
  const [layout, select] = useState<Layout | "singles" | null>(null);
  const [filter, setFilter] = useState("");
  const [expanded, expand] = useState("");
  const [many, choose] = useState<string[] | null>(null);
  const [range, setRange] = useState<RangeName>("成立以来");
  const [custom, setCustom] = useState("");
  const dateInput = useRef<HTMLInputElement>(null);
  const start = rangeStart(range, day, custom);
  const invalid = !day ? "请选择截止日期" : range === "自定义" && !start ? "请选择开始日期"
    : start > day ? "开始日期不能晚于截止日期" : "";
  const path = base + "/publication-data?report_date=" + day + (start ? "&start_date=" + start : "");
  const revision = tick + metricRevision;
  const overview = useResource<{ items: DataRow[] }>(tab === tabs[0] && !invalid ? path : null, revision);
  const [preview, show] = useState<PreviewSnapshot | null>(null),
    [detail, open] = useState<Job | null>(null);
  const [selected, check] = useState<string[]>([]),
    [reason, explain] = useState("");
  const [orderID, setOrder] = useState(createReportId);
  const [zip, format] = useState("pdf");
  const [previewKey, setPreviewKey] = useState<string>();
  const jobs = history.data?.items || [],
    active = jobs.some(waiting);
  const names = new Map(products.flatMap((p) => p.shares.map((s) => [s.id, p.name + " · " + s.name] as const)));
  const profiles = plan?.profiles || [];
  const listed = overview.data?.items || [];
  const rows = listed.filter((r) => !filter || r.share_id === filter || r.product_id === filter);
  const visibleIds = new Set(rows.map((r) => r.share_id));
  const available = profiles.filter((p) => visibleIds.has(p.share_id));
  const configured = available.filter((p) => p.basis !== "pending");
  const defaultSelection = configured.length || !filter ? configured : available;
  const shares = (many ? available.filter((p) => many.includes(p.share_id)) : defaultSelection).map((p) => p.share_id);
  const single = profiles.find((p) => p.share_id === shares[0]);
  const mode = layout || (shares.length === 1 ? single?.layout : null) || "summary";
  function inspect() {
    const p = single || profiles[0];
    inspectMetric({ product_id: p?.product_id, share_id: p?.share_id, report_date: day });
  }
  function setSelection(ids: string[] | null) {
    choose(ids);
    select(null);
  }
  function narrow(id: string) {
    setFilter(id);
    expand("");
    setSelection(null);
  }
  function configure(id: string) {
    if (!profiles.some((p) => p.share_id === id)) {
      if (profiles.length >= 50) return fail("最多配置 50 个份额，请在报表设置中调整。");
      const product = products.find((p) => p.shares.some((s) => s.id === id));
      if (!product) return fail("请刷新产品资料后再试。");
      const profile = profileFromProduct(product, id, profiles.filter((p) => p.highlight).length < 3);
      // A manual addition from the dashboard must not enlarge the automatic plan.
      change({ profiles: [...profiles, { ...profile, active: false }] });
    }
    setSettingShare(id);
    setSection(sections[0]);
    navigate(tabs[2]);
  }
  const dirty = !!editing;
  useEffect(() => {
    if (!active && tab !== tabs[1]) return;
    const t = setInterval(
      () => {
        if (document.visibilityState === "visible") reload((x) => x + 1);
      },
      jobs.some((j) => ["queued", "rendering"].includes(j.state)) ? 5000 : 30000,
    );
    return () => clearInterval(t);
  }, [tab, active, jobs.some((j) => ["queued", "rendering"].includes(j.state))]);
  useEffect(() => {
    const leave = (e: Event) => {
      if (busy || (dirty && !window.confirm("有未保存的报表资料，放弃修改并离开吗？"))) e.preventDefault();
    };
    const before = (e: BeforeUnloadEvent) => {
      if (busy || dirty) {
        e.preventDefault();
        e.returnValue = "";
      }
    };
    window.addEventListener("weekly-report-before-leave", leave);
    window.addEventListener("beforeunload", before);
    return () => {
      window.removeEventListener("weekly-report-before-leave", leave);
      window.removeEventListener("beforeunload", before);
    };
  }, [busy, dirty]);
  useEffect(() => {
    show(null);
    setOrder(createReportId());
  }, [layout, filter, many, period, range, start, day, data?.revision, tick]);
  async function run(fn: () => Promise<void>) {
    if (busy) return;
    wait(true);
    note("");
    fail("");
    try {
      await fn();
    } catch (e) {
      fail((e as Error).message);
    } finally {
      wait(false);
    }
  }
  function change(patch: Partial<Plan>) {
    if (!data || !plan) return;
    setEditing({ revision: editing?.revision ?? data.revision, plan: { ...plan, ...patch } });
    show(null);
    note("");
    fail("");
  }
  function navigate(dest: (typeof tabs)[number]) {
    go(dest);
    show(null);
    if (dest === tabs[1]) reload((x) => x + 1);
    note("");
    fail("");
    open(null);
    explain("");
  }
  async function save() {
    if (!editing) return;
    const result = await put<{ revision: number }>(base + "/publication-plan", {
      revision: editing.revision,
      config: editing.plan,
    });
    setEditing(null);
    refresh((x) => x + 1);
    setSelection(null);
    changed();
    note("已保存配置 V" + result.revision + "，历史报告保留原版本。");
  }
  async function generate(action: "preview" | "submit" | "batch", target?: Profile, key?: string) {
    // A reader may show a single share without changing the dashboard's multi-selection.
    const current = target ? undefined : preview?.publication;
    const ids = current ? current.items.map(i => i.share_id) : target ? [target.share_id] : action === "batch" ? profiles.filter((x) => x.active).map((x) => x.share_id) : shares;
    const body = {
      revision: data!.revision,
      report_date: day,
      start_date: start || null,
      mode: current?.layout || target?.layout || (action === "batch" ? "batch" : mode),
      shares: ids,
      period,
      request_id: orderID,
    };
    if (action === "preview") {
      const snap = await post<PreviewSnapshot>(base + "/publication-preview", body);
      if (!preview) setPreviewKey(key);
      show(snap);
    } else {
      const created = await post<{ items: Job[] }>(base + "/publications", body);
      setOrder(createReportId());
      navigate(tabs[1]);
      page(0);
      check([]);
      note(`已提交 ${created.items.length} 份，后台将依次生成。可离开页面，稍后回来查看。`);
    }
  }
  function reuse(job: Job) {
    if (job.shares.some((s) => !profiles.some((p) => p.share_id === s))) {
      fail("部分份额已移出当前配置，请在份额资料中核对后再生成。");
      return;
    }
    date(job.report_date);
    setPeriod(job.period);
    select(job.layout);
    setFilter(job.shares.length === 1 ? job.shares[0] : "");
    setRange(job.start_date ? "自定义" : "成立以来");
    setCustom(job.start_date || "");
    choose(job.shares);
    show(null);
    setOrder(createReportId());
    navigate(tabs[0]);
    note("已带入原报告的日期、模板和份额，请按当前资料预览后提交。原报告保留。");
    document.querySelector(".pub-desk")?.scrollIntoView({ block: "start" });
  }
  async function read(job: Job) {
    open(await api<Job>("/publications/" + job.id));
    explain("");
  }
  const blocked = busy || dirty || config.loading || !!invalid || !data?.revision || overview.loading || !overview.data;
  const props = data && plan ? { data, plan, products, change, onError: fail } : null;
  const roster = profiles.filter((p) => p.active);
  const count = (plan?.singles ? roster.length : 0) + Number(!!plan?.summary) + Number(!!plan?.oversight);
  const setting = tab === tabs[2];
  const showLegacy = () => {
    if (!dirty || window.confirm("放弃未保存的报表资料并进入自由设计吗？")) openLegacy();
  };
  const legacy = <button disabled={busy} onClick={showLegacy}><LayoutTemplate size={15} />自由设计与草稿</button>;
  const actionName = mode === "singles" ? "批量生成单品" :
    mode === "summary" ? "生成综合报表" : mode === "management" ? "生成管理层概览" : "生成单品报表";
  return (
    <div className="pub-desk">
      <div className="pd-row pd-nav">
        <h1>报表中心</h1>
        {tabs.map((t, i) => {
          const Icon = symbols[i];
          return (
            (canWrite || i !== 2) && (
              <button key={t} aria-pressed={tab === t} disabled={busy} onClick={() => navigate(t)}>
                <Icon size={15} />
                {t}
              </button>
            )
          );
        })}
        {!canWrite && legacy}
      </div>
      <div className="pd-result" aria-live="polite">
        {(error || overview.error || config.error || history.error) && (
          <div role="alert">
            {error || overview.error || config.error || history.error}{" "}
            <button
              onClick={() => {
                fail("");
                refresh((x) => x + 1);
                reload((x) => x + 1);
              }}
            >
              刷新
            </button>
          </div>
        )}
        {feedback && <p>{feedback}</p>}
      </div>
      {setting && (
        <div className="pd-row pd-sections">
          {sections.map((name) => (
            <button key={name} aria-pressed={name === section} disabled={busy}
              onClick={() => setSection(name)}>{name}</button>
          ))}
          {legacy}
        </div>
      )}
      {canWrite && (dirty || setting) && (
        <div className="pd-row pd-save">
          <span>
            {dirty ? "配置尚未保存，保存后用于后续报表" : "配置 V" + (data?.revision ?? "—") + " · 公司共用"}
          </span>
          <button
            disabled={!dirty || busy}
            onClick={() => {
              setEditing(null);
              fail("");
              refresh((x) => x + 1);
            }}
          >
            放弃修改
          </button>
          <button
            className="pd-primary"
            disabled={!dirty || busy || config.loading}
            onClick={() => void run(save)}
          >
            保存配置
          </button>
        </div>
      )}
      <fieldset disabled={busy}>
        {tab === tabs[0] && (
          <>
            <div className="pd-panel pd-dashboard">
              <div className="pd-filters">
                <label className="pd-product-filter">
                  产品及份额
                  <select aria-label="产品及份额" value={filter} onChange={(e) => narrow(e.target.value)}>
                    <option value="">全部产品</option>
                    {products.filter((p) => p.lifecycle_status !== "archived").map((p) => (
                      <optgroup key={p.id} label={p.name}>
                        {p.shares.length > 1 && <option value={p.id}>{p.name} · 全部份额</option>}
                        {p.shares.map((s) => <option key={s.id} value={s.id}>{p.name} · {s.name}</option>)}
                      </optgroup>
                    ))}
                  </select>
                </label>
                <label>
                  开始日期
                  <input ref={dateInput} type="date" max={day || undefined} value={start}
                    onChange={(e) => {
                      setCustom(e.target.value);
                      setRange(e.target.value ? "自定义" : "成立以来");
                    }} />
                </label>
                <label>
                  截止日期
                  <input type="date" required value={day} onChange={(e) => date(e.target.value)} />
                </label>
                <button aria-label="刷新报表数据" disabled={overview.loading} onClick={() => refresh((n) => n + 1)}>
                  <RefreshCw size={14} />刷新
                </button>
              </div>
              <div className="pd-switch pd-ranges">
                {ranges.map((name) => (
                  <button key={name} aria-pressed={name === range} onClick={() => {
                    if (name === "自定义") {
                      setCustom(start);
                      dateInput.current?.focus();
                    }
                    setRange(name);
                  }}>{name}</button>
                ))}
              </div>
              {invalid ? <p role="alert" className="pd-warn">{invalid}</p> : (
                <p>{start
                  ? "从所选日期起取首个有效净值，最早从份额业绩起算日算起。"
                  : "开始日期留空时，按份额业绩起算日或成立日统计。"} 点产品名看曲线，点已配置份额的指标数值直接核对。</p>
              )}
              {overview.loading && <p role="status">正在读取净值与业绩…</p>}
              {overview.data && !rows.length && <p>暂无符合条件的份额。</p>}
              {!!rows.length && (
                <PublicationData rows={rows} profiles={profiles} canWrite={canWrite} path={path} revision={revision}
                  custom={!!start} selected={shares} choose={setSelection} configure={configure}
                  expanded={expanded} expand={expand} blocked={blocked}
                  inspect={(row, key) => inspectMetric({ product_id: row.product_id, share_id: row.share_id, report_date: day, key })}
                  only={(profile, key) => void run(() => generate("preview", profile, key))} />
              )}
              {canWrite && data && plan && !dirty && !invalid && overview.data && (
                available.length ? (
                  <div className="pd-actions">
                    <strong>已选 {shares.length} / {available.length} 个份额</strong>
                    <select aria-label="快速勾选" value="" onChange={(e) => {
                      const scope = e.target.value;
                      if (scope === "all") setSelection(available.map((p) => p.share_id));
                      else if (scope === "none") setSelection([]);
                      else setSelection(available.filter((p) => scope === "plan" ? p.active : p.basis !== "pending").map((p) => p.share_id));
                    }}>
                      <option value="" disabled>快速勾选</option>
                      <option value="all">全选可出表份额</option>
                      <option value="ready">已设置收益口径（{configured.length}）</option>
                      <option value="plan">计划名单</option>
                      <option value="none">清空</option>
                    </select>
                    <span className="pd-spacer" />
                    {start ? <span>区间报告</span> : (
                      <select aria-label="报告周期" value={period} onChange={(e) => setPeriod(e.target.value as Period)}>
                        {Object.entries(periods).map(([k, s]) => <option key={k} value={k}>{s}</option>)}
                      </select>
                    )}
                    <select aria-label="报表版式" value={mode} onChange={(e) => select(e.target.value as typeof mode)}>
                      {(Object.keys(layouts) as Layout[]).map((k) =>
                        (k !== "management" || data.admin) && (
                          <option key={k} value={k} disabled={(k === "classic" || k === "focus") && shares.length !== 1}>
                            {layouts[k]}
                          </option>
                        ))}
                      {shares.length > 1 && <option value="singles">按默认版式分别出单品</option>}
                    </select>
                    {mode !== "singles" && <button disabled={blocked || !shares.length}
                      onClick={() => void run(() => generate("preview"))}>预览报表</button>}
                    <button className="pd-primary" disabled={blocked || !shares.length}
                      onClick={() => void run(() => generate("submit"))}>{actionName}</button>
                  </div>
                ) : (
                  <div className="pd-row">
                    <p>出表前请先核对份额资料和收益口径。</p>
                    <button onClick={() => navigate(tabs[2])}>报表设置</button>
                  </div>
                )
              )}
            </div>
            {canWrite && data && plan && roster.length > 0 && (
              <details className="pd-batch">
                <summary>按计划批量生成 · {roster.length} 个份额 · {count} 份报告</summary>
                <p>使用完整计划名单和版式，忽略上方勾选，沿用本次{start ? "自选区间" : "报告周期和截止日"}。</p>
                <button disabled={blocked || !count || (!data.admin && plan.oversight)}
                  onClick={() => void run(() => generate("batch"))}>按计划名单批量生成</button>
                {!data.admin && plan.oversight && <p className="pd-warn">计划含管理层概览，需管理员操作。</p>}
              </details>
            )}
          </>
        )}
        {setting && props && (
          <div className="pd-panel">
            {section === sections[0] && <ProfileSettings {...props} initialShare={settingShare} />}
            {section === sections[1] && plan && data && (
              <>
                <div className="pd-row">
                  <h3>通用业绩计算规则</h3>
                  <button onClick={inspect}>指标管理 / 数据核对</button>
                </div>
                <div className="pd-row">
                  <label>
                    回撤及风险采样
                    <select
                      value={plan.frequency}
                      onChange={(e) => change({ frequency: e.target.value as Plan["frequency"] })}
                    >
                      <option value="daily">日频 · 252</option>
                      <option value="weekly">周频 · 52</option>
                      <option value="monthly">月频 · 12</option>
                    </select>
                  </label>
                  <label>
                    无风险年利率 %
                    <input
                      type="number"
                      step="any"
                      value={plan.risk_free}
                      onChange={(e) => change({ risk_free: e.target.value })}
                    />
                  </label>
                  <label className="pd-check">
                    <input
                      type="checkbox"
                      checked={plan.short_annual}
                      onChange={(e) => change({ short_annual: e.target.checked })}
                    />
                    允许不足一年年化（最少七天）
                  </label>
                </div>
                <p>
                  通用口径按自然区间向前取值，年化按实际天数，夏普按分期超额收益与样本波动计算。
                  选用周报口径的 {profiles.filter((p) => p.weekly_method).length} 个份额使用各自的利率和年化设置，可在“份额资料”中调整。
                  未核定口径仅展示来源数据。
                </p>
                <h3>导入比较基准</h3>
                <p>
                  每次导入保存完整的新序列。CSV（UTF-8）或 XLSX，第一列日期
                  YYYY-MM-DD，第二列为正数点位。导入后到份额资料选择版本与权重。
                </p>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    const f = e.currentTarget;
                    const body = new FormData(f);
                    void run(async () => {
                      const r = await api<{ count: number; start: string; end: string }>(
                        base + "/publication-indices",
                        { method: "POST", body },
                      );
                      note(`已导入 ${r.count} 条，${r.start} 至 ${r.end}。`);
                      refresh((x) => x + 1);
                      f.reset();
                    });
                  }}
                >
                  <div className="pd-row">
                    <label>
                      基准名称
                      <input name="name" maxLength={80} required />
                    </label>
                    <label>
                      数据来源
                      <input name="source" required maxLength={500} />
                    </label>
                    <label>
                      基准文件
                      <input type="file" name="file" accept=".csv,.xlsx" required />
                    </label>
                    <button type="submit">导入点位</button>
                  </div>
                </form>
                {data.indices.map((i) => (
                  <p key={i.id}>
                    {i.name}　·　{timestamp(i.created_at)}　·　{i.id.slice(0, 6)}　·　{i.source}
                  </p>
                ))}
              </>
            )}
            {section === sections[2] && data && (
              <>
                <p>{data.next_at ? "下次运行 " + timestamp(data.next_at) :
                  data.config.enabled ? "计划待检查，请重新保存" : "每周自动生成未开启"}</p>
                <BrandSettings {...props} />
                <h3>配置版本</h3>
                <select
                  aria-label="取回旧版配置"
                  value=""
                  onChange={(e) => {
                    const rev = e.target.value;
                    if (rev)
                      void run(async () => {
                        const old = await api<PlanData>(base + "/publication-plan?revision=" + rev);
                        change(old.config);
                        note("已加载历史资料，保存将创建新版本。");
                      });
                  }}
                >
                  <option value="">载入历史版本到编辑区</option>
                  {data.versions.map((v) => (
                    <option key={v.revision} value={v.revision}>
                      V{v.revision} · {timestamp(v.created_at)}
                    </option>
                  ))}
                </select>
              </>
            )}
          </div>
        )}
        {tab === tabs[1] && (
          <div className="pd-panel">
            <div className="pd-row">
              <h3>生成记录 · 共 {history.data?.total ?? "—"} 份</h3>
              <button
                onClick={() => {
                  reload((x) => x + 1);
                  if (detail) void run(() => read(detail));
                }}
              >
                <RefreshCw size={14} />
                刷新任务
              </button>
            </div>
            {canDownload && jobs.length > 0 && (
              <div className="pd-row">
                <button onClick={() => check(jobs.filter((j) => j.state === "approved").map((j) => j.id))}>
                  只选已复核
                </button>
                <button onClick={() => check(jobs.filter(ready).map((j) => j.id))}>全选本页已生成</button>
                <button onClick={() => check([])}>清空</button>
                <select aria-label="打包格式" value={zip} onChange={(e) => format(e.target.value)}>
                  {files.map((f) => (
                    <option value={f} key={f}>
                      {f.toUpperCase()}
                    </option>
                  ))}
                </select>
                <button
                  disabled={!selected.length}
                  onClick={() =>
                    void run(() =>
                      downloadFile("/publication-bundle", "内部报告.zip", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ ids: selected, kind: zip }),
                      }),
                    )
                  }
                >
                  批量导出 ZIP（{selected.length}）
                </button>
              </div>
            )}
            {!jobs.length && !history.loading && <p>暂无生成记录。后台任务和自动周报将保存在这里。</p>}
            {jobs.map((j) => (
              <div key={j.id} className="pd-job">
                {canDownload && (
                  <input
                    aria-label={"打包 " + j.title}
                    type="checkbox"
                    disabled={!ready(j)}
                    checked={selected.includes(j.id)}
                    onChange={(e) =>
                      check(e.target.checked ? [...selected, j.id] : selected.filter((id) => id !== j.id))
                    }
                  />
                )}
                <div className="pd-grow">
                  <strong>{j.title}</strong>
                  <small>
                    {j.start_date && j.start_date + " 至 "}{j.report_date}　·　{j.shares.map((s) => names.get(s)?.split(" · ").at(-1)).join(" / ")}
                    　·　配置 V{j.plan_revision}　·　{timestamp(j.created_at)}
                  </small>
                  {j.message && <div className="pd-warn">{j.message}</div>}
                </div>
                <span className={"pd-state " + j.state}>{labels[j.state]}</span>
                {canWrite && ["failed", "waiting"].includes(j.state) && j.plan_revision !== data?.revision && (
                  <button disabled={!data} onClick={() => reuse(j)}>
                    按新版重做
                  </button>
                )}
                {canWrite && ["failed", "waiting"].includes(j.state) && j.plan_revision === data?.revision && (
                  <button
                    onClick={() =>
                      void run(async () => {
                        await post("/publications/" + j.id + "/retry");
                        reload((x) => x + 1);
                      })
                    }
                  >
                    重试
                  </button>
                )}
                {ready(j) && <button onClick={() => void run(() => read(j))}>查看报告</button>}
              </div>
            ))}
            {(history.data?.total || 0) > 52 && (
              <div className="pd-row">
                {[-52, 52].map((n) => (
                  <button
                    key={n}
                    disabled={offset + n < 0 || offset + n >= (history.data?.total || 0)}
                    onClick={() => {
                      page(offset + n);
                      check([]);
                      open(null);
                    }}
                  >
                    {n < 0 ? "上一页" : "下一页"}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
      </fieldset>
      {preview?.publication && (
        <PublicationReader snapshot={preview} initialKey={previewKey} busy={busy} error={error} canDownload={canDownload}
          names={names} profiles={profiles.filter(p => p.basis !== "pending" || p.share_id === preview.publication!.items[0].share_id)}
          onClose={() => { show(null); fail(""); }}
          onSwitch={profile => void run(() => generate("preview", profile))}
          onRefresh={updated => {
            if (updated) changed();
            void run(() => generate("preview"));
          }}
          onSubmit={() => void run(() => generate("submit"))} />
      )}
      {detail?.snapshot?.publication && (
        <PublicationReader snapshot={detail.snapshot} busy={busy} error={error} canDownload={canDownload}
          pendingReason={!!reason.trim()} onClose={() => { open(null); explain(""); fail(""); }}>
          <fieldset className="pd-detail" disabled={busy}>
            <h3>
              {detail.title} · {detail.start_date && detail.start_date + " 至 "}{detail.report_date} · {labels[detail.state]}
            </h3>
            {detail.source_changed && (
              <div className="pd-warn">这是历史快照，配置或来源已变化。请按最新资料重新生成。</div>
            )}
            {canWrite && (
              <button disabled={!data} onClick={() => { if (!reason.trim() || window.confirm("放弃未提交的复核意见并重做吗？")) reuse(detail); }}>
                按当前资料重做
              </button>
            )}
            {detail.review_note && (
              <p>
                复核记录　{detail.review_note} · {timestamp(detail.reviewed_at!)}
              </p>
            )}
            <div className="pd-row">
              {canDownload &&
                files.map((k) => (
                  <button
                    key={k}
                    onClick={() =>
                      void run(() =>
                        downloadFile(
                          "/publications/" + detail.id + "/files/" + k,
                          detail.report_date +
                            "-" +
                            detail.title.replace(/[^a-zA-Z0-9一-鿿_-]+/g, "-").slice(0, 48) +
                            "-" +
                            detail.id.slice(0, 8) +
                            "-内部核对." +
                            k,
                        ),
                      )
                    }
                  >
                    下载 {k.toUpperCase()}
                  </button>
                ))}
            </div>
            {detail.state === "ready" && canWrite && (
              <div className="pd-row">
                <label className="pd-grow">
                  复核依据或退回原因
                  <input value={reason} maxLength={1500} onChange={(e) => explain(e.target.value)} />
                </label>
                {["approved", "rejected"].map((decision) => (
                  <button
                    key={decision}
                    disabled={
                      !reason.trim() ||
                      (decision === "approved" && !!(detail.message || detail.source_changed))
                    }
                    onClick={() =>
                      void run(async () => {
                        await post("/publications/" + detail.id + "/review", { decision, note: reason });
                        reload((x) => x + 1);
                        await read(detail);
                      })
                    }
                  >
                    {decision === "approved" ? "复核通过" : "退回"}
                  </button>
                ))}
              </div>
            )}
          </fieldset>
        </PublicationReader>
      )}
      {busy && !preview && !detail && (
        <div role="status" className="pd-busy">
          正在处理…
        </div>
      )}
    </div>
  );
}
