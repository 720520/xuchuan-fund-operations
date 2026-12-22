import { useEffect, useMemo, useRef, useState } from "react";
import { api, post, put, downloadFile, useResource, type Product } from "../../api";
import { Button } from "../../components/ui/button";
import { ErrorNote, PageTitle } from "../../components/workspace-primitives";
import { reportSections, type EditorialContent, type PreviewSnapshot, type ReportDraft, type ReportList, type ReportExport } from "./types";
import "./editor.css";
import { CanvasEditor } from "./CanvasEditor";
import { initialCanvas, type CanvasLayout } from "./canvas-model";
import { ReportDesigner } from "./ReportDesigner";
import { PublicationDesk } from "./PublicationDesk";
import { MetricWorkbench } from "./MetricWorkbench";
import type { MetricDefinition, MetricScope } from "./metric-types";
import { blankCanvas, systemCanvas } from "./designer-model";

function ReportPreview({ snapshot }: { snapshot: PreviewSnapshot }) {
  const frame = useRef<HTMLIFrameElement>(null), host = useRef<HTMLDivElement>(null);
  const [previewError, setPreviewError] = useState("");
  const [width, setWidth] = useState(640), [height, setHeight] = useState(2200), [ready, setReady] = useState(false);
  const send = () => frame.current?.contentWindow?.postMessage({ type: "weekly-report-preview", snapshot }, location.origin);
  useEffect(send, [snapshot]);
  useEffect(() => {
    const observer = new ResizeObserver(entries => setWidth(entries[0].contentRect.width));
    if (host.current) observer.observe(host.current);
    const message = (event: MessageEvent) => {
      if (event.origin === location.origin && event.source === frame.current?.contentWindow && event.data?.type === "weekly-report-height" && Number.isFinite(event.data.height)) { setHeight(Math.min(24000, event.data.height)); setReady(true); setPreviewError(""); }
      if (event.origin === location.origin && event.source === frame.current?.contentWindow && event.data?.type === "weekly-report-error") setPreviewError("报告字体或图片暂未加载，请重试预览。");
    };
    window.addEventListener("message", message);
    return () => { observer.disconnect(); window.removeEventListener("message", message); };
  }, []);
  const scale = Math.min(1, width / 1280);
  return <div className="wr-preview-scroll">{previewError && <p role="alert">{previewError}<button onClick={() => { setPreviewError(""); send(); }}>重试预览</button></p>}{!ready && <p role="status">正在加载报告字体与版式…</p>}<div ref={host} className="wr-preview-host"><div style={{ height: height * scale }}><iframe ref={frame} title="周报实时预览" src="/weekly-report-preview.html" onLoad={send} style={{ width: 1280, height, transform: `scale(${scale})`, transformOrigin: "top left", border: 0 }} /></div></div></div>;
}

export function ReportCenter({ managerId, products, canWrite, canDownload }: { managerId: string; products: Product[]; canWrite: boolean; canDownload: boolean }) {
  const [studio,setStudio] = useState(true);
  const [metricScope, setMetricScope] = useState<MetricScope | null>(null);
  const [metricRevision, setMetricRevision] = useState(0);
  const catalog = useResource<{ items: MetricDefinition[] }>(studio ? null : `/managers/${managerId}/report-metric-definitions`, metricRevision);
  const [designSeed, setDesignSeed] = useState<CanvasLayout | null>(null);
  const [revision, setRevision] = useState(0), [offset, setOffset] = useState(0);
  const list = useResource<ReportList>(studio || designSeed ? null : `/managers/${managerId}/weekly-reports?limit=20&offset=${offset}`, revision);
  const [productId, setProductId] = useState(""), [shareId, setShareId] = useState("");
  const [date, setDate] = useState(() => new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai" }).format(new Date()));
  const [template, setTemplate] = useState<"standard" | "monthly">("standard");
  const [draft, setDraft] = useState<ReportDraft | null>(null), [content, setContent] = useState<EditorialContent | null>(null);
  const [versions, setVersions] = useState<{ revision: number; created_at: string }[]>([]);
  const [busy, setBusy] = useState(""), [error, setError] = useState(""), [message, setMessage] = useState("");
  const product = products.find(p => p.id === productId);
  const dirty = !!draft && JSON.stringify(content) !== JSON.stringify(draft.content);
  const historic = !!draft && draft.revision !== draft.latest_revision;
  const editable = canWrite && !historic && !busy;
  const preview = useMemo(() => draft && content ? { ...draft.snapshot, template: content.template, editorial: content, strategy_text: content.strategy_text, feature_text: content.feature_text, terms: content.terms, saved_revision: dirty ? undefined : draft.revision } : null, [draft, content, dirty]);
  useEffect(() => {
    const beforeUnload = (event: BeforeUnloadEvent) => { if (dirty) { event.preventDefault(); event.returnValue = ""; } };
    const leave = (event: Event) => { if (dirty && !window.confirm("周报有未保存的修改，确定离开并放弃修改吗？")) event.preventDefault(); };
    window.addEventListener("beforeunload", beforeUnload); window.addEventListener("weekly-report-before-leave", leave);
    return () => { window.removeEventListener("beforeunload", beforeUnload); window.removeEventListener("weekly-report-before-leave", leave); };
  }, [dirty]);
  useEffect(() => {
    if (!draft) return;
    let active = true;
    api<ReportDraft>(`/weekly-reports/${draft.id}?revision=${draft.revision}`).then(next => {
      if (active) setDraft(previous => previous && { ...previous, source_changed: next.source_changed, latest_revision: next.latest_revision });
    }).catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [metricRevision, draft?.id, draft?.revision]);
  function inspectMetric(key?: string) { setMetricScope({ product_id: draft?.product_id || productId, share_id: draft?.share_id || shareId, report_date: draft?.report_date || date, key }); }
  function mayLeave() { return !dirty || window.confirm("周报有未保存的修改，确定放弃并切换吗？"); }
  async function run(label: string, fn: () => Promise<void>) {
    setBusy(label); setError(""); setMessage("");
    try { await fn(); } catch (e) { setError((e as Error).message); } finally { setBusy(""); }
  }
  async function accept(next: ReportDraft) {
    setDraft(next); setContent(structuredClone(next.content));
    setVersions(await api(`/weekly-reports/${next.id}/versions`));
    setRevision(r => r + 1);
  }
  async function open(id: string, version?: number) {
    if (!mayLeave()) return;
    await run("正在打开", async () => accept(await api(`/weekly-reports/${id}${version ? `?revision=${version}` : ""}`)));
  }
  function change(update: Partial<EditorialContent>) { if (content) setContent({ ...content, ...update }); }
  async function save(): Promise<ReportDraft> {
    if (!draft || !content) throw new Error("请先选择草稿");
    if (!dirty) return draft;
    const next = await put<ReportDraft>(`/weekly-reports/${draft.id}`, { revision: draft.revision, content });
    await accept(next); return next;
  }
  async function exportFile(kind: "png" | "jpg" | "pdf") {
    await run("正在保存并导出", async () => {
      const saved = await save();
      const result = await post<ReportExport>(`/weekly-reports/${saved.id}/exports`, { revision: saved.revision });
      await downloadFile(result.files[kind], `周报草稿-v${saved.revision}.${kind}`);
      setMessage(`已导出保存版本 V${saved.revision}，内容与该版本一致。`);
    });
  }
  function beginDesign(seed: CanvasLayout, copy = false) {
    if (!copy && !mayLeave()) return;
    setDraft(null); setContent(null); setDesignSeed(structuredClone(seed)); setError(''); setMessage('');
  }
  return <div className="wr-center">
    <PageTitle title="报表中心" eyebrow="PRODUCT REPORTS" text="按份额核对净值和业绩，制作产品报告与公司汇总。" />
    {studio && <PublicationDesk managerId={managerId} products={products} canWrite={canWrite} canDownload={canDownload}
      Preview={ReportPreview} openLegacy={()=>setStudio(false)} inspectMetric={setMetricScope} metricRevision={metricRevision} changed={()=>setMetricRevision(v=>v+1)}/>}
    {!studio && <button className="pd-back" onClick={()=>{
      if (!window.dispatchEvent(new Event("weekly-report-before-leave",{cancelable:true}))) return;
      setDesignSeed(null);setDraft(null);setContent(null);setStudio(true);
    }}>← 返回报表工作台</button>}
    {!studio && <div className="wr-notice">自由画布与旧版草稿保留历史快照。已配置的收益口径随来源更新，导出仅供内部核对。</div>}
    {!studio && !designSeed && <div className="wr-actions"><Button variant="outline" disabled={!!busy} onClick={() => inspectMetric()}>指标管理 / 数据核对</Button></div>}
    {catalog.error && <ErrorNote error={catalog.error} />}
    {metricScope && <MetricWorkbench managerId={managerId} products={products} scope={metricScope} canWrite={canWrite} canDownload={canDownload} onClose={() => setMetricScope(null)} onChanged={() => setMetricRevision(r => r + 1)} />}
    {!studio && (designSeed ? <ReportDesigner metricDefinitions={catalog.data?.items || []} metricsRevision={metricRevision} onManageMetrics={setMetricScope} managerId={managerId} products={products} canDownload={canDownload} seed={designSeed} onBack={() => setDesignSeed(null)} onCreated={() => setRevision(r => r + 1)} onOpen={next => { setDesignSeed(null); void run("正在打开", async () => accept(next)); }} /> : <>
    {canWrite && <div className="wr-start"><div><h2>新建报表</h2><p>先设计版式，也可以加载模板修改；产品稍后再选。</p></div><Button onClick={() => beginDesign(blankCanvas())}>新建空白画布</Button><Button variant="outline" onClick={() => beginDesign(systemCanvas('standard'))}>使用模板</Button></div>}
    {canWrite && <details className="wr-legacy"><summary>按产品快速新建（原入口）</summary><form className="wr-create" onSubmit={event => { event.preventDefault(); if (mayLeave()) void run("正在新建", async () => accept(await post(`/managers/${managerId}/weekly-reports`, { product_id: productId, share_id: shareId, report_date: date, template }))); }}>
      <label>产品<select aria-label="周报产品" required value={productId} disabled={!!busy} onChange={e => { setProductId(e.target.value); setShareId(""); }}><option value="">选择产品</option>{products.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
      <label>报告份额<select aria-label="周报份额" required value={shareId} disabled={!!busy} onChange={e => setShareId(e.target.value)}><option value="">明确选择份额</option>{product?.shares.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
      <label>报告日期<input aria-label="周报日期" type="date" required value={date} disabled={!!busy} onChange={e => setDate(e.target.value)} /></label>
      <label>版式<select aria-label="新建版式" value={template} disabled={!!busy} onChange={e => setTemplate(e.target.value as typeof template)}><option value="standard">标准版</option><option value="monthly">月度版</option></select></label>
      <Button disabled={!!busy || !shareId} type="submit">新建草稿</Button>
    </form></details>}
    <ErrorNote error={error || list.error} />
    {message && <p role="status" className="wr-message">{message}</p>}
    <div className="wr-workspace">
      <aside className="wr-list"><h3>已保存草稿 <small>{list.data?.total ?? 0}</small></h3>
        {!list.data?.items.length && <p className="muted">暂无草稿，可先创建空白画布或使用模板。</p>}
        {list.data?.items.map(item => <button key={item.id} disabled={!!busy} className={draft?.id === item.id ? "active" : ""} onClick={() => void open(item.id)}><strong>{item.title}</strong><small>{item.report_date} · V{item.revision}</small></button>)}
        <div className="wr-pagination"><button disabled={!!busy || offset === 0} onClick={() => setOffset(v => v - 20)}>上一页</button><button disabled={!!busy || offset + 20 >= (list.data?.total || 0)} onClick={() => setOffset(v => v + 20)}>下一页</button></div>
      </aside>
      {draft && content && preview ? <div className="wr-detail">
        <div className="wr-actions"><div><strong>{historic ? "历史版本" : "正在编辑"} V{draft.revision}</strong><span>{dirty ? " · 有未保存修改" : " · 已保存"}</span></div>
          <select aria-label="草稿历史版本" disabled={!!busy} value={draft.revision} onChange={e => void open(draft.id, Number(e.target.value))}>{versions.map(v => <option key={v.revision} value={v.revision}>V{v.revision}{v.revision === draft.latest_revision ? "（最新）" : "（只读）"}</option>)}</select>
          {canWrite && !historic && <Button disabled={!!busy || !dirty} onClick={() => void run("正在保存", async () => { await save(); setMessage("草稿已保存，新版本可随时回看。"); })}>保存草稿</Button>}
          {canWrite && <Button variant="outline" disabled={!!busy} onClick={() => beginDesign(content.canvas && content.layout_mode === 'canvas' ? content.canvas : initialCanvas(content), true)}>复制版式 / 保存为模板</Button>}
          {canDownload && (["png", "jpg", "pdf"] as const).map(kind => <Button key={kind} variant="outline" disabled={!!busy} onClick={() => void exportFile(kind)}>导出 {kind.toUpperCase()}</Button>)}
          {busy && <span role="status">{busy}…</span>}
        </div>
        {draft.source_changed && <div className="wr-notice">指标来源或核对状态已变化，当前预览仍为保存时版本。{canWrite && !historic && <button disabled={!!busy || dirty} onClick={() => void run("正在更新数据", async () => accept(await post(`/weekly-reports/${draft.id}/refresh`, { revision: draft.revision })))}>更新来源并保存新版本</button>}{dirty && " 请先保存文案。"}</div>}
        <details className="wr-data-status"><summary>数据状态 · {draft.snapshot.warnings?.length || 0}项待核对 · {draft.snapshot.provenance.source_count}条来源记录</summary>{draft.snapshot.warnings?.map(w => <p key={w}>{w}</p>)}<p>份额：{draft.snapshot.product.share_label}；净值截至：{draft.snapshot.nav_date || "暂无"}。可在“指标管理 / 数据核对”查看依据并核对；原始净值请到“净值与估值”修正。</p></details>
        <div className="wc-mode"><button className={content.layout_mode !== "canvas" ? "active" : ""} disabled={!editable} onClick={() => change({ layout_mode: "template" })}>模板排版</button><button className={content.layout_mode === "canvas" ? "active" : ""} disabled={!editable} onClick={() => change({ layout_mode: "canvas", canvas: content.canvas || initialCanvas(content) })}>自由画布</button><span>两种布局独立保存，导出当前模式。</span></div>
        {content.layout_mode === "canvas" && content.canvas ? <CanvasEditor key={draft.id + ":" + draft.revision} layout={content.canvas} report={preview} editable={editable} metricDefinitions={catalog.data?.items || []} onInspectMetric={inspectMetric} onChange={canvas => change({ canvas })} /> : <div className="wr-editor-layout"><fieldset disabled={!editable} className="wr-fields">
          <label>报告标题<input aria-label="报告标题" maxLength={200} value={content.title} onChange={e => change({ title: e.target.value })} /></label>
          <label>报告版式<select value={content.template} onChange={e => change({ template: e.target.value as typeof template })}><option value="standard">标准版</option><option value="monthly">月度版</option></select></label>
          <label>策略介绍<textarea aria-label="策略介绍" rows={7} maxLength={8000} value={content.strategy_text} onChange={e => change({ strategy_text: e.target.value })} /></label>
          <label>产品特点<textarea aria-label="产品特点" rows={3} maxLength={2000} value={content.feature_text} onChange={e => change({ feature_text: e.target.value })} /></label>
          <details open><summary>模块显示与顺序</summary>{content.section_order.map((key, index) => <div className="wr-section-control" key={key}><label><input type="checkbox" checked={!content.hidden_sections.includes(key)} disabled={key === "information" || !editable} onChange={e => change({ hidden_sections: e.target.checked ? content.hidden_sections.filter(v => v !== key) : [...content.hidden_sections, key] })} />{reportSections.find(s => s.key === key)?.label}</label>{[-1, 1].map(step => <button type="button" key={step} aria-label={`${reportSections.find(s => s.key === key)?.label}${step < 0 ? "上移" : "下移"}`} disabled={!editable || index + step < 0 || index + step >= content.section_order.length} onClick={() => { const order = [...content.section_order]; [order[index], order[index + step]] = [order[index + step], order[index]]; change({ section_order: order }); }}>{step < 0 ? "↑" : "↓"}</button>)}</div>)}</details>
          <details><summary>产品要素（可编辑文案）</summary>{content.terms.map((term, index) => <div className="wr-term" key={index}>{(["left_label", "left_value", "right_label", "right_value"] as const).map((field, i) => <label key={field}>{["左侧名称", "左侧内容", "右侧名称", "右侧内容"][i]}<textarea rows={i % 2 ? 2 : 1} maxLength={i % 2 ? 1000 : 40} value={term[field]} onChange={e => change({ terms: content.terms.map((t, j) => j === index ? { ...t, [field]: e.target.value } : t) })} /></label>)}<button type="button" onClick={() => change({ terms: content.terms.filter((_, i) => i !== index) })}>移除此行</button></div>)}<button type="button" disabled={!editable || content.terms.length >= 12} onClick={() => change({ terms: [...content.terms, { left_label: "", left_value: "", right_label: "", right_value: "" }] })}>添加一行</button></details>
        </fieldset><div className="wr-preview"><div className="wr-preview-heading"><strong>实时预览</strong><span>图片按此版式导出 · PDF使用A4分页</span></div><ReportPreview snapshot={preview} /></div></div>}
      </div> : <div className="wr-empty"><h2>从一份周报开始</h2><p>从空白画布或模板开始，编辑后选择产品与份额，再生成周报。</p><p>保存后可重新打开；每次保存都保留一个历史版本。</p></div>}
    </div>
    </>)}
  </div>;
}
