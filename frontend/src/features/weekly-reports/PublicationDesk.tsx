import { useEffect, useRef, useState, type ComponentType } from "react";
import {
  CalendarClock,
  ChartNoAxesCombined,
  FileText,
  LayoutTemplate,
  LibraryBig,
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
  type Period,
  type Plan,
  type Job,
  type Layout,
  type PlanData,
} from "./publication-model";
import { BrandSettings, ProfileSettings } from "./PublicationSettings";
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
const tabs = ["制作报表", "份额资料", "指标与基准", "品牌与计划", "任务与复核"] as const;
const symbols = [FileText, LibraryBig, ChartNoAxesCombined, CalendarClock, TableProperties];
const ready = (job: Job) => ["approved", "rejected", "ready"].includes(job.state);
const waiting = (job: Job) => ["queued", "rendering", "waiting"].includes(job.state);
function TemplateCard({ layout, checked, select }: { layout: Layout; checked: boolean; select: () => void }) {
  return (
    <button type="button" aria-pressed={checked} className="pd-template" onClick={select}>
      <div className={"pd-sample pd-" + layout} aria-hidden="true">
        <i />
        <div />
        <div />
        <svg viewBox="0 0 120 30">
          <path
            strokeWidth="2.1"
            stroke="currentColor"
            fill="none"
            d="M0 24L8 21L13 22L18 18L24 19L34 13L40 14L48 3L56 16L67 19L78 15L87 17L98 9L105 12L114 5L120 8"
          />
        </svg>
        <div />
      </div>
      <div>
        <strong>{layouts[layout]}</strong>
        <small>
          {
            {
              classic: "区间收益与基准",
              summary: "产品总表与重点策略",
              focus: "持仓分析与产品定位",
              management: "规模、风险与异常",
            }[layout]
          }
        </small>
      </div>
    </button>
  );
}
export function PublicationDesk({
  managerId,
  products,
  canWrite,
  canDownload,
  Preview,
  openLegacy,
  inspectMetric,
  metricRevision,
  changed,
}: {
  managerId: string;
  products: Product[];
  canWrite: boolean;
  canDownload: boolean;
  Preview: ComponentType<{ snapshot: PreviewSnapshot }>;
  openLegacy: () => void;
  inspectMetric: (scope: MetricScope) => void;
  metricRevision: number;
  changed: () => void;
}) {
  const base = "/managers/" + managerId;
  const [tab, go] = useState<(typeof tabs)[number]>(canWrite ? tabs[0] : tabs[4]);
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
  const [period, setPeriod] = useState<Period>("weekly"),
    [mode, select] = useState<Layout>("classic");
  const [one, pick] = useState(""),
    [many, choose] = useState<string[] | null>(null);
  const [preview, show] = useState<PreviewSnapshot | null>(null),
    [detail, open] = useState<Job | null>(null);
  const [selected, check] = useState<string[]>([]),
    [reason, explain] = useState("");
  const [orderID, setOrder] = useState(createReportId);
  const [zip, format] = useState("pdf");
  const viewRef = useRef<HTMLDivElement>(null);
  const jobs = history.data?.items || [],
    active = jobs.some(waiting);
  const names = new Map(products.flatMap((p) => p.shares.map((s) => [s.id, p.name + " · " + s.name] as const)));
  const profiles = plan?.profiles || [],
    singles = mode === "classic" || mode === "focus";
  const single = profiles.some((p) => p.share_id === one) ? one : profiles[0]?.share_id;
  function inspect() {
    const p = profiles.find((p) => p.share_id === single);
    inspectMetric({ product_id: p?.product_id, share_id: p?.share_id, report_date: day });
  }
  const group = profiles.filter((p) => (many ? many.includes(p.share_id) : p.active)).map((p) => p.share_id);
  const shares = singles ? (single ? [single] : []) : group;
  const dirty = !!editing;
  useEffect(() => {
    if (!active && tab !== tabs[4]) return;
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
  }, [mode, one, many, period, day, data?.revision, metricRevision]);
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
    if (dest === tabs[4]) reload((x) => x + 1);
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
    choose(null);
    changed();
    note("已保存配置 V" + result.revision + "，历史报告保留原版本。");
  }
  async function generate(action: "preview" | "submit" | "batch") {
    const ids = action === "batch" ? profiles.filter((x) => x.active).map((x) => x.share_id) : shares;
    const body = {
      revision: data!.revision,
      report_date: day,
      mode: action === "batch" ? "batch" : mode,
      shares: ids,
      period,
      request_id: orderID,
    };
    if (action === "preview") {
      const snap = await post<PreviewSnapshot>(base + "/publication-preview", body);
      show(snap);
      setTimeout(() => viewRef.current?.scrollIntoView({ block: "start", behavior: "smooth" }), 30);
    } else {
      const created = await post<{ items: Job[] }>(base + "/publications", body);
      setOrder(createReportId());
      navigate(tabs[4]);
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
    pick(job.shares[0]);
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
    setTimeout(() => viewRef.current?.scrollIntoView({ block: "start", behavior: "smooth" }), 30);
  }
  const alerts = (s: PreviewSnapshot) =>
    s.publication &&
    [...s.publication.waits, ...s.publication.issues].map((x, i) => (
      <p key={i} className="pd-warn">
        {x}
      </p>
    ));
  const blocked = busy || dirty || config.loading || !day || !data?.revision;
  const props = data && plan ? { data, plan, products, change, onError: fail } : null;
  const roster = profiles.filter((p) => p.active);
  const count = (plan?.singles ? roster.length : 0) + Number(!!plan?.summary) + Number(!!plan?.oversight);
  const pending = roster.filter((p) => p.basis === "pending").length;
  const configured = profiles.filter((p) => p.basis !== "pending");
  const setting = tabs[0] !== tab && tab !== tabs[4];
  return (
    <div className="pub-desk">
      <div className="pd-row pd-nav">
        {tabs.map((t, i) => {
          const Icon = symbols[i];
          return (
            (canWrite || i === 4) && (
              <button key={t} aria-pressed={tab === t} disabled={busy} onClick={() => navigate(t)}>
                <Icon size={15} />
                {t}
              </button>
            )
          );
        })}
        <button
          disabled={busy}
          onClick={() => {
            if (!dirty || window.confirm("放弃未保存的报表资料并进入自由设计吗？")) openLegacy();
          }}
        >
          <LayoutTemplate size={15} />
          自由设计与草稿
        </button>
      </div>
      <div className="pd-result" aria-live="polite">
        {(error || config.error || history.error) && (
          <div role="alert">
            {error || config.error || history.error}{" "}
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
        {tab === tabs[0] && data && plan && (
          <>
            <div className="pd-row pd-status">
              <span>
                <CalendarClock size={16} />{" "}
                {data.next_at
                  ? "下次运行 " + timestamp(data.next_at)
                  : plan.enabled
                    ? "计划待检查，请重新保存"
                    : "每周自动生成未开启"}
              </span>
              {!!roster.length && (
                <small>
                  计划 {roster.length} 个份额 · 每批 {count} 份
                  {pending > 0 && " · " + pending + " 个份额待核定口径"}
                </small>
              )}
              <button onClick={() => navigate(tabs[3])}>
                <Settings2 size={15} />
                设置计划
              </button>
            </div>
            <div className="pd-templates">
              {(Object.keys(layouts) as Layout[])
                .filter((k) => k !== "management" || data.admin)
                .map((k) => (
                  <TemplateCard key={k} layout={k} checked={mode === k} select={() => select(k)} />
                ))}
            </div>
            <div className="pd-panel">
              <div className="pd-row">
                <h3>
                  {layouts[mode]} · {periods[period]}
                </h3>
                <button onClick={inspect}>指标管理 / 数据核对</button>
              </div>
              <div className="pd-row">
                <label>
                  报告周期
                  <select value={period} onChange={(e) => setPeriod(e.target.value as Period)}>
                    {Object.entries(periods).map(([k, s]) => (
                      <option key={k} value={k}>
                        {s}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  报告截止日
                  <input type="date" value={day} onChange={(e) => date(e.target.value)} />
                </label>
                {singles && (
                  <label className="pd-grow">
                    产品及份额
                    <select value={single || ""} onChange={(e) => pick(e.target.value)}>
                      {!profiles.length && <option value="">请先添加份额资料</option>}
                      {profiles.map((p) => (
                        <option key={p.share_id} value={p.share_id}>
                          {names.get(p.share_id) || p.alias}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
              </div>
              {!profiles.length ? (
                <div className="pd-start">
                  <strong>先选择实际份额，核对业绩起算日及分红。</strong>
                  <p>模板会自动引用净值，产品条款与费率只需在发生变化时更新。</p>
                  <button className="pd-primary" onClick={() => navigate(tabs[1])}>
                    配置首个份额
                  </button>
                </div>
              ) : (
                <>
                  {!singles && (
                    <>
                      <p>按资料顺序汇总。可在份额资料中调整顺序及重点展示名单。</p>
                      <div className="pd-row">
                        <button onClick={() => choose(profiles.map((p) => p.share_id))}>全选</button>
                        <button
                          disabled={!configured.length}
                          onClick={() => choose(configured.map((p) => p.share_id))}
                        >
                          只选已设置收益口径的份额（{configured.length}）
                        </button>
                        <button onClick={() => choose([])}>清空</button>
                        <button onClick={() => choose(null)}>使用计划名单</button>
                      </div>
                      {profiles.map((p) => (
                        <label key={p.share_id} className="pd-check">
                          <input
                            type="checkbox"
                            checked={group.includes(p.share_id)}
                            onChange={(e) =>
                              choose(
                                e.target.checked ? [...group, p.share_id] : group.filter((k) => k !== p.share_id),
                              )
                            }
                          />
                          {names.get(p.share_id) || p.alias}
                          {p.highlight && mode === "summary" ? "　· 重点展示" : ""}
                        </label>
                      ))}
                    </>
                  )}
                  <div className="pd-row">
                    <button
                      disabled={blocked || !shares.length}
                      onClick={() => void run(() => generate("preview"))}
                    >
                      预览实际数据
                    </button>
                    <button
                      className="pd-primary"
                      disabled={blocked || !shares.length}
                      onClick={() => void run(() => generate("submit"))}
                    >
                      提交后台生成
                    </button>
                    <button
                      disabled={blocked || !count || !roster.length || (!data.admin && plan.oversight)}
                      onClick={() => void run(() => generate("batch"))}
                    >
                      按计划名单批量生成
                    </button>
                  </div>
                  {!data.admin && plan.oversight && (
                    <p className="pd-warn">计划含管理层概览，整批执行和变更配置需由管理员操作。</p>
                  )}
                  <p>
                    批量使用计划中勾选的份额及报表类型，沿用本页周期和截止日。所有导出供内部核对，复核后仍需按公司流程使用。
                  </p>
                </>
              )}
            </div>
            {preview && (
              <div className="pd-panel" ref={viewRef}>
                {alerts(preview)}
                <Preview snapshot={preview} />
              </div>
            )}
          </>
        )}
        {setting && props && (
          <div className="pd-panel">
            {tab === tabs[1] && <ProfileSettings {...props} />}
            {tab === tabs[2] && plan && data && (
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
            {tab === tabs[3] && data && (
              <>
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
        {tab === tabs[4] && (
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
                  下载 ZIP（{selected.length}）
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
                    {j.report_date}　·　{j.shares.map((s) => names.get(s)?.split(" · ").at(-1)).join(" / ")}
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
            {detail?.snapshot && (
              <div ref={viewRef} className="pd-detail">
                <h3>
                  {detail.title} · {labels[detail.state]}
                </h3>
                {detail.source_changed && (
                  <div className="pd-warn">这是历史快照，配置或来源已变化。请按最新资料重新生成。</div>
                )}
                {canWrite && (
                  <button disabled={!data} onClick={() => reuse(detail)}>
                    按当前资料重做
                  </button>
                )}
                {alerts(detail.snapshot)}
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
                  <button onClick={() => open(null)}>收起报告</button>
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
                <Preview snapshot={detail.snapshot} />
              </div>
            )}
          </div>
        )}
      </fieldset>
      {busy && (
        <div role="status" className="pd-busy">
          正在处理…
        </div>
      )}
    </div>
  );
}
