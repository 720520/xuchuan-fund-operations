import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowLeft, Check, ChevronRight, Minus, PanelRight, Plus, RefreshCw } from "lucide-react";
import { downloadFile, post, useResource } from "../../api";
import { MetricEvidence } from "./MetricEvidence";
import { metricStatus } from "./metric-types";
import { layouts, type Profile } from "./publication-model";
import { reviewQueue, type ReportCell } from "./reader-model";
import { ReportPreview } from "./ReportPreview";
import type { DisplayValue, PreviewSnapshot } from "./types";
import "./reader.css";

type Props = {
  snapshot: PreviewSnapshot;
  busy: boolean;
  error: string;
  canDownload: boolean;
  onClose: () => void;
  initialKey?: string;
  profiles?: Profile[];
  names?: Map<string, string>;
  onSwitch?: (p: Profile) => void;
  onRefresh?: (changed: boolean) => void;
  onSubmit?: () => void;
  children?: ReactNode;
  pendingReason?: boolean;
};

const common: Record<string, string> = {
  unit_nav: "单位净值", accumulated_nav: "累计净值", net_assets: "资产净值", total_shares: "总份额",
  since: "累计收益", annualized: "年化收益", drawdown_since: "最大回撤", sharpe: "夏普比率",
  volatility: "年化波动", calmar: "卡玛比率", week: "近一周", month: "近一月", three_months: "近三月",
  six_months: "近半年", one_year: "近一年", mtd: "本月以来", qtd: "本季以来", ytd: "今年以来",
  drawdown_ytd: "今年以来最大回撤",
};
const status = (v: DisplayValue) => metricStatus[v.review_status || ""] || "未记录";

type ReviewEntry = { revision: number; kind: string; by: string; at: string; payload: { note: string } };

function ReviewHistory({ path, version }: { path: string; version: number }) {
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const result = useResource<{ items: ReviewEntry[]; total: number }>(open ? path + "&offset=" + offset : null, version);
  return <details className="pr-history" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>核对历史 · {version} 条</summary>
    {result.loading && <p role="status">正在读取记录…</p>}
    {result.error && <p role="alert">{result.error}</p>}
    {result.data?.items.map(entry => <article key={entry.revision}>
      <strong>{entry.kind === "verified" ? "核对通过" : "退回修正"} · {entry.by}</strong>
      <small>{new Date(entry.at).toLocaleString("zh-CN")}</small>
      <p>{entry.payload.note}</p>
    </article>)}
    {version > 20 && <div className="pr-decisions">
      <button disabled={!offset} onClick={() => setOffset(offset - 20)}>上一页记录</button>
      <button disabled={offset + 20 >= version} onClick={() => setOffset(offset + 20)}>下一页记录</button>
    </div>}
  </details>;
}

export function PublicationReader({ snapshot, busy, error, onClose, initialKey, profiles, names, onSwitch,
  onRefresh, onSubmit, canDownload, children, pendingReason }: Props) {
  const edition = snapshot.publication!;
  const { items, start_date, layout } = edition;
  const history = !onSubmit;
  const single = layout === "classic" || layout === "focus";
  const primaryKeys = [
    ...(layout === "management" ? ["net_assets", "total_shares"] : ["unit_nav", "accumulated_nav"]),
    "since", "annualized", "drawdown_since", "sharpe",
  ];
  const dialog = useRef<HTMLDialogElement>(null);
  const panel = useRef<HTMLElement>(null);
  const [visible, setVisible] = useState(true);
  const [zoom, setZoom] = useState<number | null>(null);
  const [scale, setScale] = useState(100);
  const [cells, setCells] = useState<ReportCell[]>([]);
  const [share, setShare] = useState(items[0].share_id);
  const [key, setKey] = useState(initialKey || (layout === "focus" ? "accumulated_nav" : primaryKeys[0]));
  const [note, setNote] = useState("");
  const [working, setWorking] = useState(false);
  const [failure, fail] = useState("");
  const [revision, reload] = useState(0);
  const item = items.find(i => i.share_id === share) || items[0];
  const { metrics, share_id, profile } = item;
  const keys = Object.keys(metrics);
  const selected = metrics[key];
  const label = (id: string) => id === "since" && start_date ? "区间收益" : common[id] || id;
  const options = single && profiles ? profiles : items.map(i => i.profile);
  const { count, next } = reviewQueue(items, cells, { share: share_id, key });
  const printed = cells.filter(c => c.share === share_id).map(c => c.key);
  const extra = keys.filter(k => !printed.includes(k));
  const grid = [...new Set([...primaryKeys.filter(k => printed.includes(k)), ...printed, ...primaryKeys])]
    .filter(k => metrics[k]).slice(0, 6);
  const scope = { share_id, report_date: snapshot.report_date, ...(start_date && { start_date }) };
  const path = "/products/" + profile.product_id + "/report-metrics";
  const query = "?" + new URLSearchParams(scope);
  const result = useResource<{ metrics: Record<string, DisplayValue> }>(path + query, revision);
  const current = result.data?.metrics[key];
  const matches = !!current && !!selected.fingerprint && current.fingerprint === selected.fingerprint
    && current.review_status === selected.review_status;
  const locked = busy || working;
  const warnings = [...edition.waits, ...edition.issues];
  const start = item.actual_start || item.method?.start;
  const dirty = !!note.trim() || !!pendingReason;
  useEffect(() => {
    const node = dialog.current!;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    node.showModal();
    return () => {
      node.close();
      document.body.style.overflow = overflow;
    };
  }, []);
  useEffect(() => {
    if (!dirty && !working) return;
    function guard(event: BeforeUnloadEvent) { event.preventDefault(); event.returnValue = ""; }
    function leave(event: Event) {
      if (working || !window.confirm("放弃未提交的意见并离开报表吗？")) event.preventDefault();
    }
    window.addEventListener("beforeunload", guard);
    window.addEventListener("weekly-report-before-leave", leave);
    return () => {
      window.removeEventListener("beforeunload", guard);
      window.removeEventListener("weekly-report-before-leave", leave);
    };
  }, [dirty, working]);

  function close() {
    if (!locked && (!dirty || window.confirm("放弃未提交的意见并返回列表吗？"))) onClose();
  }
  function pick(id: string, field: string) {
    if (locked) return;
    if (id !== share_id || key !== field) {
      if (note.trim() && !window.confirm("放弃未提交的指标核对意见并切换吗？")) return;
      setNote("");
      fail("");
      if (single && onSwitch && id !== share_id) {
        const target = options.find(p => p.share_id === id);
        if (!target) return;
        onSwitch(target);
      } else {
        setShare(id);
      }
      setKey(field);
    }
    setVisible(true);
    if (panel.current) {
      panel.current.scrollTop = 0;
      if (window.matchMedia("(max-width: 800px)").matches) {
        requestAnimationFrame(() => panel.current?.querySelector(".pr-focus")?.scrollIntoView({ block: "start" }));
      }
    }
  }
  async function execute(action: () => Promise<void>) {
    if (locked) return;
    setWorking(true);
    fail("");
    try { await action(); } catch (e) { fail((e as Error).message); } finally { setWorking(false); }
  }
  function refresh(changed: boolean) {
    fail("");
    reload(n => n + 1);
    onRefresh?.(changed);
  }
  function decide(decision: "verified" | "rejected") {
    if (!matches || !onRefresh || !note.trim() || result.loading) return;
    void execute(async () => {
      await post(path + "/" + key + "/review", {
        ...scope, fingerprint: current.fingerprint, revision: current.cell_revision, decision, note: note.trim(),
      });
      setNote("");
      refresh(true);
    });
  }

  return (
    <dialog aria-label={history ? "查看历史报表" : "报表预览"} ref={dialog} className="pd-reader"
      onCancel={event => { event.preventDefault(); close(); }}>
      <div className="pr-bar">
        <button disabled={locked} onClick={close}><ArrowLeft size={16} />返回列表</button>
        <div className="pr-title">
          <strong>{history ? "历史报表" : layouts[layout]} · {edition.period_label}</strong>
          <small>{start_date && start_date + " 至 "}{snapshot.report_date}</small>
        </div>
        <div className="pr-zoom">
          <button aria-label="缩小" disabled={scale <= 20} onClick={() => setZoom(Math.max(20, scale - 10))}><Minus size={15}/></button>
          <button aria-label="原始大小" title="原始大小" onClick={() => setZoom(100)}>{scale}%</button>
          <button aria-label="放大" disabled={scale >= 200} onClick={() => setZoom(Math.min(200, scale + 10))}><Plus size={15}/></button>
          <button aria-pressed={zoom === null} onClick={() => setZoom(null)}>适宽</button>
        </div>
        {onRefresh && <button disabled={locked} aria-label="刷新预览" title="刷新预览" onClick={() => refresh(false)}><RefreshCw size={15}/></button>}
        <button aria-pressed={visible} onClick={() => setVisible(!visible)}>
          <PanelRight size={16}/>{visible ? "收起核对" : "展开核对"}
        </button>
        {onSubmit && <button className="pd-primary" disabled={locked || dirty || !!(current && !matches)}
          title={dirty ? "请先提交或清空核对意见" : ""} onClick={onSubmit}>生成报表</button>}
      </div>
      {(error || failure) && <div role="alert" className="pr-alert">{error || failure}</div>}
      {locked && <div role="status" className="pr-progress">正在处理…</div>}
      <div className={"pr-body" + (visible ? "" : " pr-wide")}>
        <ReportPreview snapshot={snapshot} zoom={zoom} onScale={setScale}
          activeShare={share_id} activeKey={visible ? key : undefined} onMetric={pick} onCells={setCells} />
        <aside hidden={!visible} ref={panel} aria-label="指标核对">
          <div className="pr-head">
            <h2>{history ? "指标快照" : "指标核对"}</h2>
            {!history && <button disabled={locked || !next} onClick={() => next && pick(next.share, next.key)}>
              下一待核 · {count}<ChevronRight size={14}/>
            </button>}
          </div>
          <select aria-label="预览份额" value={share_id} disabled={locked || options.length < 2}
            onChange={event => pick(event.target.value, key)}>
            {options.map(p => {
              const entry = items.find(i => i.share_id === p.share_id);
              const name = entry ? (entry.profile.alias || entry.product.name) + " · " + entry.product.share_label
                : names?.get(p.share_id) || p.alias;
              return <option key={p.share_id} value={p.share_id}>{name}</option>;
            })}
          </select>
          <p className="pr-caption">{start && item.nav_date ? "实际区间　" + start + " 至 " + item.nav_date
            : start_date ? "区间内暂无有效净值" : "净值日　" + (item.nav_date || "暂无有效净值")}</p>
          <div className="pr-grid">
            {grid.map(id => <button key={id} aria-pressed={key === id}
              title={status(metrics[id])} onClick={() => pick(share_id, id)}>
              <span>{label(id)}{metrics[id].review_status === "verified" && <Check size={13} />}
                {metrics[id].review_status === "rejected" && " · 退回"}</span>
              <b>{metrics[id].raw == null ? "—" : metrics[id].display}</b>
            </button>)}
          </div>
          <p className="pr-caption">点报表中的指标数值，可在这里查看依据。</p>
          {warnings.length > 0 && <details className="pr-warnings">
            <summary>报表提示 · {warnings.length} 条</summary>
            {warnings.map((msg, i) => <p key={i}>{msg}</p>)}
          </details>}
          <div className="pr-focus">
            <select aria-label="核对指标" value={key} onChange={event => pick(share_id, event.target.value)} disabled={locked}>
              {[printed, extra].map((group, i) => !!group.length && (
                <optgroup key={i} label={i ? "其他指标" : "报表指标"}>
                  {group.map(id => <option key={id} value={id}>{label(id)} · {status(metrics[id])}</option>)}
                </optgroup>
              ))}
            </select>
            <strong>{selected.display}</strong>
          </div>
          {result.loading ? <p role="status">正在核对来源…</p> : result.error ? <p role="alert">{result.error}</p>
            : !matches ? <p className="pd-warn">{history ? "当前来源或核对状态已变化，仅展示生成时的数值和状态。"
              : "指标来源或核对状态已变化，请刷新预览后重新核对。"}</p> : <>
              {current.raw == null && current.candidate_display && <p>来源候选值　{current.candidate_display}</p>}
              {current.levels && <p>期末复权值 {Number(current.levels[1]).toFixed(6)} ÷ 期初复权值 {Number(current.levels[0]).toFixed(6)} − 1 = {current.candidate_display}</p>}
              {item.benchmark_name && item.benchmark[key]?.raw != null && <p>{item.benchmark_name}　{item.benchmark[key].display}
                {item.excess[key]?.raw != null && "　超额收益 " + item.excess[key].display}</p>}
              {history && current.review && <p className="pr-caption">以下为与快照数值和状态匹配的当前核对信息。</p>}
              <MetricEvidence value={current} />
              {canDownload && current.source?.document_id && <button disabled={locked}
                onClick={() => void execute(() => downloadFile("/documents/" + current.source!.document_id + "/download", "指标来源文件"))}>
                下载来源原件</button>}
              {onRefresh && current.can_review && <>
                <label>核对依据或退回原因
                  <textarea rows={2} maxLength={2000} aria-label="指标核对意见" disabled={locked}
                    value={note} onChange={event => setNote(event.target.value)} placeholder="填写依据后提交，结果同步到预览" />
                </label>
                <div className="pr-decisions">
                  <button className="pd-primary" disabled={locked || !note.trim()} onClick={() => decide("verified")}>核对通过</button>
                  <button disabled={locked || !note.trim()} onClick={() => decide("rejected")}>退回修正</button>
                </div>
                {!!current.cell_revision && <ReviewHistory key={share_id + key} version={current.cell_revision}
                  path={path + "/" + key + "/history" + query} />}
              </>}
            </>}
          {children}
        </aside>
      </div>
    </dialog>
  );
}
