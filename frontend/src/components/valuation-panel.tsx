import { Fragment, useEffect, useId, useState } from "react";
import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis, CartesianGrid } from "recharts";
import { number, post, timestamp } from "../api";
import { useQueryResource } from "../query-resource";
import { valuationAmount as amount, valuationPage, valuationReparseMessage, type ValuationDates, type ValuationDetail, type ValuationReparseResult } from "../valuation";
import { Button } from "./ui/button";
import { Empty, ErrorNote, Status } from "./workspace-primitives";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "./ui/table";
import "../valuation.css";

const statusText: Record<string, string> = { ready: "已采用版本", conflict: "存在不同版本", needs_review: "需要核对" };
const navLabels: Record<string, string> = { unit_nav: "单位净值", accumulated_nav: "累计净值", net_assets: "资产净值", total_shares: "总份额" };
const pct = (v: number) => Number.isFinite(v) ? `${number(v * 100, 2)}%` : "—";

export function ValuationPanel({ productId, revision, canWrite, onOpenMail, onSaved, initialDate }: {
  productId: string; revision: number; canWrite: boolean; onOpenMail: (id: string) => void; onSaved: () => void; initialDate?: string;
}) {
  const viewId = useId();
  const [before, setBefore] = useState("");
  const [date, setDate] = useState(initialDate || "");
  const [candidate, setCandidate] = useState("");
  const [tab, setTab] = useState("overview");
  const [category, setCategory] = useState("全部"), [page, setPage] = useState(0);
  const [sourceRow, setSourceRow] = useState<number | null>(null), [sources, setSources] = useState(false);
  const [localRevision, setLocalRevision] = useState(0), [busy, setBusy] = useState(false), [error, setError] = useState(""), [reason, setReason] = useState("");
  const [reparsing, setReparsing] = useState(false), [reparseNotice, setReparseNotice] = useState("");
  const [reparseRequest, setReparseRequest] = useState<{ documentId: string; requestId: string | null; productId: string; day: string; handled: boolean } | null>(null);
  const dates = useQueryResource<ValuationDates>(`/products/${productId}/valuations${before ? `?before=${before}` : ""}`, revision + localRevision);
  const days = dates.data?.items || [];
  const day = date || days[0]?.date || "";
  const state = useQueryResource<ValuationDetail>(day ? `/products/${productId}/valuations/${day}${candidate ? `?snapshot_id=${candidate}` : ""}` : null, revision + localRevision);
  const detail = state.data, payload = detail?.payload, summary = payload?.summary;
  const tracking = reparseRequest?.productId === productId && reparseRequest.day === day && !reparseRequest.handled;
  const reparseState = useQueryResource<ValuationReparseResult>(tracking ? `/documents/${reparseRequest.documentId}/reparse` : null, localRevision);
  const parsePending = Boolean(tracking) || ["queued", "processing"].includes(detail?.source_parse_status || "");
  useEffect(() => {
    if (!parsePending) return;
    const timer = window.setInterval(() => setLocalRevision(v => v + 1), 4000);
    return () => window.clearInterval(timer);
  }, [parsePending, productId, day, candidate]);
  useEffect(() => {
    const result = reparseState.data;
    if (!tracking || !result || reparseState.loading) return;
    if (result.request_id !== reparseRequest.requestId) {
      setReparseNotice("该原件已有另一条重新解析请求，请刷新查看最新处理结果。");
    } else {
      if (["queued", "processing"].includes(result.status)) return;
      setReparseNotice(valuationReparseMessage(result));
      if (result.snapshot_id && result.product_id === productId && result.date === day) {
        setCandidate(result.snapshot_id); setReason(""); setSourceRow(null);
      }
    }
    setReparseRequest(previous => previous ? { ...previous, handled: true } : null);
    setLocalRevision(v => v + 1);
  }, [tracking, reparseState.data, reparseState.loading, reparseRequest, productId, day]);
  function changeDate(value: string) { setDate(value); setCandidate(""); setReason(""); setCategory("全部"); setPage(0); setSourceRow(null); setError(""); setReparseNotice(""); setReparseRequest(null); }
  async function reparse() {
    if (!canWrite || !detail?.primary_document_id || busy || reparsing || parsePending || state.loading) return;
    setReparsing(true); setError(""); setReparseNotice("");
    try {
      const response = await post<{ request_id: string | null }>(`/documents/${detail.primary_document_id}/reparse`);
      setReparseRequest({ documentId: detail.primary_document_id, requestId: response.request_id, productId, day, handled: false });
      setReparseNotice("已提交当前附件，将使用当前规则重新解析。");
      setLocalRevision(v => v + 1);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "重新解析提交失败，请重试"); }
    finally { setReparsing(false); }
  }
  async function selectVersion() {
    if (!detail || busy || reparsing || parsePending || state.loading) return;
    setBusy(true); setError("");
    try {
      await post(`/products/${productId}/valuations/${day}/select`, { snapshot_id: detail.snapshot_id, revision: detail.revision, reason });
      setCandidate(""); setReason(""); setLocalRevision(v => v + 1); onSaved();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "采用版本失败"); setLocalRevision(v => v + 1); }
    finally { setBusy(false); }
  }
  if (!day) return <section className="panel"><ErrorNote error={dates.error} /><Empty title={dates.loading ? "正在读取估值明细…" : "尚无已解析估值表"} text="收到支持的资产估值表后，后台会按产品和估值日解析。净值表只有摘要，不能推算完整持仓。" /></section>;
  const ledger = payload?.accounts.filter(a => a.level === 1) || [];
  const margin = ledger.find(a => a.code === "1031")?.market_value;
  const holdingRows = valuationPage(payload?.holdings || [], category, page);
  const categories = [...new Set(payload?.holdings.map(h => h.category) || [])];
  const primary = detail?.sources.find(s => s.id === detail.primary_document_id);
  const comparison = detail?.comparison;
  const curve = days.filter(d => d.status === "ready" && d.summary).map(d => ({ date: d.date, nav: Number(d.summary!.unit_nav) })).reverse();
  return <div className="valuation-workspace">
    <div className="valuation-toolbar"><div><h2>估值明细</h2><span className="muted">产品总口径 · 金额默认万元</span></div><div className="row-actions">
      <label>估值日期 <select aria-label="估值日期" value={day} disabled={busy || reparsing} onChange={e => changeDate(e.target.value)}>
        {date && !days.some(d => d.date === date) && <option value={date}>{date}</option>}
        {days.map(d => <option key={d.date} value={d.date}>{d.date}{d.status !== "ready" ? " · 待核对" : ""}</option>)}
      </select></label>
      {dates.data?.next_before && <Button variant="ghost" disabled={busy || reparsing} onClick={() => { setBefore(dates.data!.next_before!); changeDate(""); }}>更早日期</Button>}
      {before && <Button variant="ghost" disabled={busy || reparsing} onClick={() => { setBefore(""); changeDate(""); }}>回到最近</Button>}
      {canWrite && <Button variant="outline" disabled={!detail?.primary_document_id || state.loading || busy || reparsing || parsePending} onClick={() => void reparse()}>
        {reparsing ? "正在提交…" : parsePending ? "解析处理中…" : "重新解析"}
      </Button>}
      <Button variant="outline" onClick={() => setSources(v => !v)} aria-expanded={sources}>核对与来源</Button>
    </div></div>
    <ErrorNote error={dates.error || state.error || reparseState.error || error} />
    {(parsePending || reparseNotice || ["skipped", "review"].includes(detail?.source_parse_status || "")) && <p className="inline-note" role="status">{parsePending ? "正在使用当前规则重新解析原件，完成后自动展示本次结果。" : reparseNotice || detail?.source_parse_message || "原件尚未完成解析，可点击重新解析复核当前附件。"}</p>}
    {!detail || !summary || !payload ? <p role="status">{state.loading ? "正在读取该日估值表…" : "未能取得估值明细，请刷新后重试。"}</p> : <>
      <div className="valuation-state"><Status state={detail.status === "ready" ? "completed" : "review"} text={detail.valid && detail.snapshot_id !== detail.active_snapshot_id ? "校验通过 · 待确认采用" : detail.status === "ready" && detail.snapshot_id !== detail.active_snapshot_id ? "保留版本 · 非当前采用" : statusText[detail.status]} /><span>估值日 {detail.date}</span><span>{detail.versions.length}个内容版本 · 当前版本{detail.sources.length}份来源</span></div>
      {(detail.versions.length > 1 || detail.status !== "ready") && <section className="valuation-version">
        <div className="row-actions"><label>查看版本 <select aria-label="估值版本" value={detail.snapshot_id} disabled={busy || reparsing} onChange={e => { setCandidate(e.target.value); setSourceRow(null); setReason(""); setReparseNotice(""); }}>
          {detail.versions.map((v, i) => <option key={v.id} value={v.id}>版本{i + 1}{v.id === detail.active_snapshot_id ? " · 当前采用" : ""}{!v.valid ? " · 勾稽未通过" : ""} · 净资产{amount(v.summary.net_assets)}万元 · {v.holdings_count}条持仓</option>)}
        </select></label></div>
        <p>同日不同内容分别保留。下方展示所选版本，收到时间更晚不会自动替换已采用版本。</p>
        {canWrite && detail.valid && (detail.status !== "ready" || detail.snapshot_id !== detail.active_snapshot_id) && <form className="valuation-version-form" onSubmit={e => { e.preventDefault(); void selectVersion(); }}>
          <label>采用原因<input required maxLength={2000} aria-label="采用版本的原因" value={reason} onChange={e => setReason(e.target.value)} placeholder="填写已核对的更正依据" /></label>
          <Button disabled={busy || reparsing || parsePending || state.loading || !reason.trim()} type="submit">{busy ? "正在保存…" : "确认采用此版本"}</Button>
        </form>}
        {!detail.valid && <p className="parse-error">该版本勾稽未通过，可查看原件，但不能采用。</p>}
      </section>}
      <div className="valuation-metrics">
        <div><span>资产净值（万元）</span><strong>{amount(summary.net_assets)}</strong><small>资产 {amount(summary.assets)} − 负债 {amount(summary.liabilities)}</small></div>
        <div><span>单位净值</span><strong>{number(summary.unit_nav, 4)}</strong><small>{summary.daily_return === null ? "原表未提供日增长率" : `原表日增长率 ${number(Number(summary.daily_return) * 100, 4)}%`}</small></div>
        <div><span>保证金 / 净资产</span><strong>{margin == null ? "未列示" : pct(Number(margin) / Number(summary.net_assets))}</strong><small>保证金余额 {amount(margin)} 万元</small></div>
      </div>
      {payload.summary_derivations?.liabilities && <p className="valuation-note">负债合计 0 元（经勾稽推导）。{payload.summary_derivations.liabilities.reason}</p>}
      <div className="valuation-tabs" role="tablist" aria-label="估值明细视图">{[["overview", "资金与净值"], ["holdings", "持仓明细"], ["changes", "日间变化"]].map(([key, label]) => <button type="button" role="tab" id={`${viewId}-tab-${key}`} aria-controls={`${viewId}-content`} aria-selected={tab === key} key={key} onClick={() => setTab(key)}>{label}</button>)}</div>
      <div id={`${viewId}-content`} role="tabpanel" aria-labelledby={`${viewId}-tab-${tab}`}>
        {tab === "overview" && <div className="valuation-columns">
          <section className="panel"><div className="panel-head"><h3>资金与投资余额</h3><span>万元 / 净资产占比</span></div>
            {ledger.filter(a => a.code.startsWith("1")).map(a => <div className="valuation-balance" key={a.code}><div><span>{a.name}</span><span>{amount(a.market_value)} <small>· {a.market_value == null ? "—" : pct(Number(a.market_value) / Number(summary.net_assets))}</small></span></div><div className="valuation-track"><div style={{ width: `${Math.min(100, Math.abs(Number(a.market_value || 0) / Number(summary.net_assets || 1)) * 100)}%` }} /></div></div>)}
            <p className="valuation-note">保证金、备付金与银行存款分别展示，不能直接视为可提款金额。</p>
          </section>
          <div className="valuation-stack"><section className="panel"><div className="panel-head"><h3>单位净值走势</h3><span>已采用、无待核对的估值日</span></div>
            {curve.length ? <div className="valuation-chart"><ResponsiveContainer width="100%" height="100%"><LineChart data={curve} margin={{ top: 8, right: 18, bottom: 4, left: 6 }}><CartesianGrid vertical={false} stroke="var(--border)" /><XAxis dataKey="date" tickFormatter={v => v.slice(5)} minTickGap={24} tick={{ fontSize: 11 }} /><YAxis domain={["auto", "auto"]} tick={{ fontSize: 11 }} width={60} tickFormatter={v => Number(v).toFixed(4)} /><Tooltip formatter={v => [number(Number(v), 4), "单位净值"]} /><Line dataKey="nav" stroke="var(--valuation-accent)" strokeWidth={2} dot={curve.length < 10} isAnimationActive={false} /></LineChart></ResponsiveContainer></div> : <p>暂无可展示的已采用净值。</p>}
            <p className="valuation-note">总份额 {number(summary.total_shares, 2)} 份 · 累计净值 {number(summary.accumulated_nav, 4)}</p>
          </section><section className="panel"><div className="panel-head"><h3>负债与待结算</h3><span>万元</span></div>
            {ledger.filter(a => a.code.startsWith("2") || a.code.startsWith("3")).map(a => <div className="valuation-liability" key={a.code}><span>{a.name}{a.code === "3102" ? "（账面净额）" : ""}</span><strong>{amount(a.market_value)}</strong></div>)}
            <p className="valuation-note">清算资金往来与衍生工具抵销关系用于总账核对，不重复计入净资产。</p>
          </section></div>
        </div>}
        {tab === "holdings" && <section className="panel"><div className="panel-head"><h3>证券与合约持仓 · {holdingRows.total}条</h3><select aria-label="持仓分类" value={category} onChange={e => { setCategory(e.target.value); setPage(0); setSourceRow(null); }}>{["全部", ...categories].map(c => <option key={c}>{c}</option>)}</select></div>
          <Table><TableHeader><TableRow>{["标的 / 合约", "方向", "数量", "金额（万元）", "估值增值（万元）", "依据"].map(s => <TableHead key={s}>{s}</TableHead>)}</TableRow></TableHeader><TableBody>{holdingRows.items.map(h => <Fragment key={h.code}><TableRow><TableCell>{h.name}<small className="block-sub">{h.category} · {h.code.split(".").at(-1)}</small></TableCell><TableCell>{h.direction || "—"}</TableCell><TableCell className="numeric">{number(h.quantity, 2)}</TableCell><TableCell className="numeric">{amount(h.market_value)}<small className="block-sub">{h.amount_basis}</small></TableCell><TableCell className="numeric">{amount(h.valuation_gain)}</TableCell><TableCell><Button variant="ghost" aria-expanded={sourceRow === h.row} onClick={() => setSourceRow(sourceRow === h.row ? null : h.row)}>第{h.row}行</Button></TableCell></TableRow>{sourceRow === h.row && <TableRow><TableCell colSpan={6}><div className="valuation-row-source">{h.account_group}<br />科目 {h.code} · {payload.sheet} 第{h.row}行<br />行情 {number(h.price, 4)} · 本币成本 {number(h.cost, 2)}元 · 本币市值 {number(h.market_value, 2)}元<br />行号对应：{primary?.filename || "首次解析原件"}{primary?.can_download && <> · <a href={`/api/documents/${primary.id}/download`}>下载原件</a></>}</div></TableCell></TableRow>}</Fragment>)}</TableBody></Table>
          {!holdingRows.total && <p className="valuation-note">{category !== "全部" ? "该分类暂无持仓明细。" : payload.checks.some(c => c.status === "failed") ? "估值表存在待核对项，不能将未识别明细视为没有持仓；请查看核对与来源。" : "该日估值表未列示证券或合约持仓；银行存款等余额请在“资金与净值”查看。"}</p>}
          <div className="row-actions valuation-pagination"><span>第{holdingRows.index + 1} / {holdingRows.pages}页</span><Button variant="outline" disabled={!holdingRows.index} onClick={() => { setPage(holdingRows.index - 1); setSourceRow(null); }}>上一页</Button><Button variant="outline" disabled={holdingRows.index + 1 >= holdingRows.pages} onClick={() => { setPage(holdingRows.index + 1); setSourceRow(null); }}>下一页</Button></div>
          <p className="valuation-note">期货名义规模与期权账面市值不混合汇总。估值增值是相对成本的差额，不是当日收益。</p>
        </section>}
        {tab === "changes" && <section className="panel"><div className="panel-head"><h3>相邻估值日对比</h3>{comparison?.status === "available" && <span>{comparison.before_date} → {comparison.after_date}</span>}</div>
          {comparison?.status !== "available" ? <p>{comparison?.message}</p> : <>
            <div className="valuation-metrics compact"><div><span>净资产变化（万元）</span><strong>{amount(comparison.net_assets_change, 10000, true)}</strong></div><div><span>份额变化（份）</span><strong>{amount(comparison.shares_change, 1, true)}</strong></div><div><span>持仓数量变化</span><strong>{comparison.holdings?.length || 0}条</strong></div></div>
            <Table><TableHeader><TableRow>{["标的 / 合约", "变化", "前日数量", "当日数量"].map(s => <TableHead key={s}>{s}</TableHead>)}</TableRow></TableHeader><TableBody>{comparison.holdings?.map(h => <TableRow key={h.code}><TableCell>{h.name}<small className="block-sub">{h.category} · {h.direction || "—"}</small></TableCell><TableCell>{{ appeared: "新增明细", disappeared: "明细消失", quantity: "数量变化" }[h.kind]}</TableCell><TableCell className="numeric">{number(h.before, 2)}</TableCell><TableCell className="numeric">{number(h.after, 2)}</TableCell></TableRow>)}</TableBody></Table>
            {!comparison.holdings?.length && <p>期末持仓数量均未变化，日内仍可能发生交易。</p>}
            <details className="valuation-account-changes"><summary>科目余额变化（万元）</summary><Table><TableHeader><TableRow>{["科目", "前日", "当日", "变化"].map(s => <TableHead key={s}>{s}</TableHead>)}</TableRow></TableHeader><TableBody>{comparison.accounts?.map(a => <TableRow key={a.code}><TableCell>{a.name}</TableCell><TableCell className="numeric">{amount(a.before)}</TableCell><TableCell className="numeric">{amount(a.after)}</TableCell><TableCell className="numeric">{amount(a.difference, 10000, true)}</TableCell></TableRow>)}</TableBody></Table></details>
          </>}
          <p className="valuation-note">净资产变化包含申赎、分红和费用影响。缺失记录不按零计算，持仓快照差异不等同逐笔成交。</p>
        </section>}
      </div>
      <div className="valuation-check-strip"><span>{detail.valid ? "✓ 估值表勾稽通过" : "估值表勾稽待核对"}</span><span>{detail.nav_check.message}</span></div>
      {sources && <section className="panel valuation-sources"><h3>核对与来源</h3><div className="valuation-check-grid">{payload.checks.map(c => <div key={c.key}><Status state={c.status === "passed" ? "completed" : "review"} text={c.status === "passed" ? "一致" : c.status === "failed" ? "有差异" : "暂不能核对"} /><strong>{c.label}</strong>{c.count != null && <small>{c.count}项汇总关系</small>}{c.status === "failed" && c.difference != null && <small>差额 {number(c.difference, 6)}</small>}{c.errors?.map(e => <small key={e.code}>第{e.row}行 {e.code}：{e.reason || `差额 ${e.difference}`}</small>)}{!!c.derived_zero_rows?.length && <small>第{c.derived_zero_rows.join("、")}行原汇总为空，下级完整抵销后为零；原空值保留。</small>}</div>)}</div>
        <h4>同日有效净值核对</h4><p>{detail.nav_check.message}</p>{detail.nav_check.fields.length > 0 && <Table><TableHeader><TableRow>{["字段", "估值表", "有效净值", "差额"].map(s => <TableHead key={s}>{s}</TableHead>)}</TableRow></TableHeader><TableBody>{detail.nav_check.fields.map(f => <TableRow key={f.field}><TableCell>{navLabels[f.field]}</TableCell><TableCell>{number(f.valuation, f.field.includes("nav") ? 4 : 2)}</TableCell><TableCell>{number(f.nav, f.field.includes("nav") ? 4 : 2)}</TableCell><TableCell>{f.difference ?? "—"}</TableCell></TableRow>)}</TableBody></Table>}
        {!!payload.classes.length && <><h4>份额类别</h4><Table><TableHeader><TableRow><TableHead>类别</TableHead><TableHead>净资产（万元）</TableHead><TableHead>份额（份）</TableHead></TableRow></TableHeader><TableBody>{payload.classes.map(c => <TableRow key={c.code}><TableCell>{c.name}<small className="block-sub">{c.code}</small></TableCell><TableCell>{amount(c.net_assets)}</TableCell><TableCell>{number(c.total_shares, 2)}</TableCell></TableRow>)}</TableBody></Table><p className="valuation-note">类别金额用于核对总基金，不与总基金重复相加。</p></>}
        <h4>原始附件</h4><p className="valuation-note">表内行号以首次解析原件为准：{payload.sheet}，净资产取 L{payload.summary_rows.net_assets}（市值 / 本币）。</p>
        {detail.sources.map(s => <div className="valuation-source" key={s.id}><span>{s.filename}<small>{timestamp(s.received_at)}{s.id === detail.primary_document_id ? " · 首次解析原件" : " · 相同内容来源"}</small></span><div className="row-actions">{s.mail_ids.map((id, i) => <Button key={id} variant="ghost" onClick={() => onOpenMail(id)}>来源邮件{s.mail_ids.length > 1 ? i + 1 : ""}</Button>)}{s.can_download && <><a href={`/api/documents/${s.id}/preview`} target="_blank" rel="noopener noreferrer">预览</a><a href={`/api/documents/${s.id}/download`}>下载</a></>}</div></div>)}
      </section>}
    </>}
  </div>;
}
