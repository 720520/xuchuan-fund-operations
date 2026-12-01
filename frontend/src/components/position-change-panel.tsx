import { useEffect, useRef, useState } from "react";
import { FileText, RefreshCw, Upload, ChevronRight, X } from "lucide-react";
import { api, post, type BusinessMatter, type Doc } from "../api";
import { useQueryResource } from "../query-resource";
import { isSingleTrade, tradePayload, completionReady, factSummary, initialReview, kinds, mergeRecognition, missingReasons, recognizedFields, reviewConfirmationDate, shareAmount, stages, type DirtyFields, type PositionChange as Change, type ReviewForm, type Snapshot } from "../position-review";
import { DocumentPreview } from "./document-preview";
import { RemoteRecordPicker } from "./remote-record-picker";
import { Button } from "./ui/button";
import { Empty, ErrorNote } from "./workspace-primitives";
import "../position-review.css";

type Props = { managerId: string; revision: number; productId?: string; changeId?: string; canWrite: boolean; canDownload: boolean; onOpenMail: (id: string) => void; onSaved?: () => void; onCompleted?: () => void };
type CachedReview = { change: Change; form: ReviewForm; dirty: DirtyFields };
export function PositionChangePanel(props: Props) {
  return <PositionChangeWorkspace key={`${props.managerId}:${props.productId || ""}:${props.changeId || ""}`} {...props} />;
}
function PositionChangeWorkspace(props: Props) {
  const [status, setStatus] = useState("pending");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState(props.changeId || "");
  const [refresh, setRefresh] = useState(0);
  const cache = useRef(new Map<string, CachedReview>());
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if ([...cache.current.values()].some(item => Object.values(item.dirty).some(Boolean))) event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);
  const query = new URLSearchParams({ limit: "50", offset: String(offset) });
  if (status) query.set("status", status);
  if (props.productId) query.set("product_id", props.productId);
  const list = useQueryResource<{ items: Change[]; total: number }>(props.changeId ? null : `/managers/${props.managerId}/position-changes?${query}`, props.revision + refresh);
  const detail = useQueryResource<Change>(selected ? `/position-changes/${selected}` : null, props.revision + refresh);
  useEffect(() => { if (!selected && list.data?.items.length) setSelected(list.data.items[0].id); }, [selected, list.data]);
  return <section className="panel position-change-panel" aria-label="份额变化与确认单">
    <div className="pr-titlebar"><div><h3>份额核对</h3><p>查看变化、补充依据，一处完成核对。</p></div><Button variant="outline" onClick={() => setRefresh(x => x + 1)}><RefreshCw size={14} />刷新</Button></div>
    <ErrorNote error={list.error || detail.error} />
    <div className={`pr-workspace ${props.changeId ? "pr-single" : ""}`}>
      {!props.changeId && <aside className="pr-queue" aria-label="份额核对列表">
        <div className="pr-queue-heading"><strong>核对事项</strong><span className="pr-count">{list.data?.total ?? "—"} 项</span></div>
        <select className="pr-status-filter" aria-label="筛选份额变化状态" value={status} onChange={event => { setStatus(event.target.value); setOffset(0); }}><option value="pending">待处理</option>{Object.entries(stages).map(([key, label]) => <option key={key} value={key}>{label}</option>)}<option value="">全部状态</option></select>
        <div className="pr-queue-items">{list.data?.items.map(change => <button type="button" className={`pr-person ${selected === change.id ? "is-selected" : ""}`} aria-pressed={selected === change.id} key={change.id} onClick={() => setSelected(change.id)}>
          <span className="pr-person-top"><strong>{change.investor_name}</strong><span className="pr-chip">{change.status === "completed" ? "已办结" : change.change_kind === "missing" ? "新表未列示" : stages[change.status]}</span></span>
          <span className="pr-person-product">{change.product_name} · {change.share_name}</span>
          <span className="pr-person-amount">{shareAmount(change.change_kind === "missing" ? change.before.units : change.delta)} <small>份</small></span>
          <span>{change.status === "completed" ? (change.missing_reason === "redeemed" ? "已核实全部赎回" : "已完成核对") : change.change_kind === "missing" ? "最后已知份额 → 当前未知" : "持仓净变化 · 待依据核对"}</span><span>新表日期　{change.after.date}</span>
        </button>)}</div>
        {list.loading && <p className="pr-queue-hint" role="status">正在读取…</p>}
        {!list.loading && !list.error && !list.data?.items.length && <p className="pr-queue-hint">当前筛选下暂无核对事项。</p>}
        {(list.data?.total || 0) > 50 && <div className="pr-pagination"><Button variant="ghost" disabled={!offset || list.loading} onClick={() => setOffset(x => x - 50)}>上一页</Button><span>{offset / 50 + 1}</span><Button variant="ghost" disabled={list.loading || offset + 50 >= (list.data?.total || 0)} onClick={() => setOffset(x => x + 50)}>下一页</Button></div>}
        <p className="pr-queue-hint pr-queue-bottom">切换事项保留本页填写；离开前请保存待跟进。</p>
      </aside>}
      <div className="pr-detail-slot">{detail.loading && !detail.data && <p role="status">正在读取变化记录…</p>}
        {!selected && !list.loading && <Empty title="暂无待核对事项" text="收到新的持仓变化或未列示提醒后，可在这里核对。" />}
        {detail.data && <ChangeReview key={detail.data.id} {...props} change={detail.data} cache={cache.current} refresh={() => { setRefresh(x => x + 1); props.onSaved?.(); }} />}
      </div>
    </div>
  </section>;
}

function ChangeReview({ change: latest, refresh, cache, ...props }: Props & { change: Change; refresh: () => void; cache: Map<string, CachedReview> }) {
  // Cache the edit version with its fields, so switching and polling cannot silently defeat a 409.
  const [change, setChange] = useState(cache.get(latest.id)?.change || latest);
  const [form, setForm] = useState(() => cache.get(latest.id)?.form || initialReview(latest));
  const [dirty, setDirty] = useState<DirtyFields>(cache.get(latest.id)?.dirty || {});
  const [document, setDocument] = useState<Doc>();
  const [matter, setMatter] = useState<BusinessMatter>();
  const [showPicker, setShowPicker] = useState(false);
  const [preview, setPreview] = useState<{ id: string; filename: string }>();
  const previewTrigger = useRef<HTMLButtonElement | null>(null);
  const previewPanel = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (preview && window.matchMedia("(max-width: 1000px)").matches) {
      previewPanel.current?.scrollIntoView({ block: "start" });
    }
  }, [preview]);
  const [allDocuments, setAllDocuments] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const upload = useRef<HTMLInputElement>(null);
  const requestBusy = useRef(false);
  const editable = props.canWrite && change.status !== "completed";
  const stale = latest.revision > change.revision;
  const locked = busy || stale;
  const missing = change.change_kind === "missing";
  const redeemed = change.status === "completed" && change.missing_reason === "redeemed" && change.business_type === "redemption";
  const recognized = recognizedFields(change);
  const hasUnsaved = Object.values(dirty).some(Boolean);
  useEffect(() => { cache.set(change.id, { change, form, dirty }); }, [cache, change, form, dirty]);
  function edit<K extends keyof ReviewForm>(field: K, value: ReviewForm[K]) {
    setForm(previous => ({ ...previous, [field]: value })); setDirty(previous => ({ ...previous, [field]: true })); setMessage("");
  }
  async function act(operation: () => Promise<Change>, savedDraft = false) {
    if (requestBusy.current) return;
    requestBusy.current = true; setBusy(true); setError(""); setMessage("");
    try {
      const saved = await operation();
      const persisted = savedDraft || saved.status === "completed";
      const nextForm = persisted ? initialReview(saved) : mergeRecognition(form, dirty, saved);
      const nextDirty = persisted ? {} : dirty;
      // A save may finish after the user switches records; update that record's cache too.
      cache.set(saved.id, { change: saved, form: nextForm, dirty: nextDirty });
      setChange(saved); setForm(nextForm); setDirty(nextDirty);
      if (persisted) setMessage(saved.status === "completed" ? saved.matters.length ? "已保存核对结果及关联申赎记录，持仓余额保持不变。" : "已办结，持仓余额保持不变。" : "已保存，仍保留在待跟进列表。");
      refresh(); if (saved.status === "completed") props.onCompleted?.();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "处理失败，请刷新后重试"); refresh(); }
    finally { requestBusy.current = false; setBusy(false); }
  }
  const fields = { revision: change.revision, business_type: form.kind || null, confirmation_date: reviewConfirmationDate(change, form), missing_reason: form.reason || null, notes: form.notes, transaction: tradePayload(form) };
  function sources(snapshot: Snapshot) { return <div className="pr-sources">{props.canDownload && snapshot.document_id && <a href={`/api/documents/${snapshot.document_id}/download`}>持仓原件 ↗</a>}{snapshot.mail_item_id && <button type="button" onClick={() => props.onOpenMail(snapshot.mail_item_id!)}>来源邮件 ↗</button>}</div>; }
  return <section className={`position-change-review ${preview && props.canDownload ? "pr-with-preview" : ""}`} aria-label="确认单核对详情">
    <div className="pr-editor">
    <header className="pr-review-head"><div><span className="pr-eyebrow">投资者份额核对</span><div className="pr-identity"><h4>{change.investor_name}</h4><span className="pr-chip">{change.status === "completed" ? "已办结" : missing ? "新表未列示 · 待核实" : recognized ? "确认单已识别 · 待核对" : stages[change.status]}</span></div><p>{change.product_name} · {change.share_name}</p></div></header>
    <div className="pr-review-body">
      {stale && <div className="pr-conflict" role="alert">记录已有更新，当前填写仍保留。请载入最新记录，重新核对后保存。<Button variant="outline" disabled={busy} onClick={() => { setChange(latest); setForm(initialReview(latest)); setDirty({}); setDocument(undefined); setMatter(undefined); setError(""); setMessage(""); }}>放弃本地填写并载入最新记录</Button></div>}
      <div className="pr-comparison"><div><span className="pr-eyebrow">{missing ? "最后已知份额" : "上期持仓"} · {change.before.date}</span><strong className="pr-amount">{shareAmount(change.before.units)}<small>份</small></strong>{sources(change.before)}</div><ChevronRight className="pr-arrow" size={20} /><div><span className="pr-eyebrow">{redeemed ? "全部赎回确认" : "最新持仓表"} · {redeemed ? change.confirmation_date : change.after.date}</span><strong className={`pr-amount ${missing ? "pr-unknown" : ""}`}>{redeemed ? "0.000000" : missing ? "未列示" : shareAmount(change.after.units)}{(!missing || redeemed) && <small>份</small>}</strong>{sources(change.after)}</div><div className="pr-delta"><span className="pr-eyebrow">份额变化</span><strong className="pr-amount">{redeemed ? "已确认全部赎回" : missing ? "暂无法确定" : shareAmount(change.delta)}</strong><span className="pr-eyebrow">{redeemed ? "原持仓快照保留" : missing ? "当前余额待核实" : "份 · 实际业务以依据为准"}</span></div></div>
      <p className="pr-guidance">{missing ? "未列示不等于清仓；保留最后已知份额，待依据核实。" : change.review_reason ? "原始份额存在歧义，请核对账户身份与原件；可选填核实结论。" : "持仓净变化仅供核对，业务类型与确认日期以确认依据为准。"}</p>
      <section className="pr-evidence" aria-label="确认依据"><div className="pr-section-heading"><h5>确认依据 <small>{change.documents.length ? `已关联 ${change.documents.length} 份` : "尚未关联"}</small></h5><span>优先复用已有资料</span></div>
        {!change.documents.length && <div className="pr-evidence-row"><FileText className="pr-file-icon" size={22} /><div className="pr-file-text"><strong>补充托管确认单或其他核对依据</strong><small>关联已归档原件，或上传新文件</small></div></div>}
        {change.documents.map(doc => <div className="pr-evidence-row pr-attached" key={doc.id}><FileText className="pr-file-icon" size={22} /><div className="pr-file-text"><strong>{doc.filename}</strong><small>{doc.method === "automatic" ? "自动匹配 · 待人工核对" : doc.method === "business_matter" ? "来自关联申赎 · 原件待核对" : doc.recognized.length ? "已关联 · 识别结果待核对" : "已关联 · 请按原件核对填写"}</small>{doc.recognized.map((record, index) => record.share_match_note && <small key={index}>{record.share_match_note}</small>)}</div><div className="pr-evidence-actions">{doc.mail_item_id && <Button variant="ghost" onClick={() => props.onOpenMail(doc.mail_item_id!)}>来源邮件</Button>}{props.canDownload && <Button variant="ghost" aria-expanded={preview?.id === doc.document_id} aria-controls={`pr-preview-${change.id}`} onClick={event => { previewTrigger.current = event.currentTarget; setPreview({ id: doc.document_id, filename: doc.filename }); }}>查看原件</Button>}{editable && <Button variant="ghost" disabled={locked} onClick={() => void act(() => post(`/position-changes/${change.id}/documents/${doc.document_id}/remove`, { revision: change.revision }))}>移除</Button>}</div></div>)}
        {editable && <><div className="pr-evidence-toolbar"><Button variant="outline" disabled={locked} onClick={() => setShowPicker(value => !value)}>{showPicker ? "收起资料选择" : "选择已有资料"}</Button><Button variant="outline" disabled={locked} onClick={() => upload.current?.click()}><Upload size={14} />上传</Button><input ref={upload} className="pr-hidden-upload" aria-label="上传份额变化确认单" type="file" disabled={locked} onChange={event => { const file = event.target.files?.[0]; event.target.value = ""; if (!file) return; const body = new FormData(); body.set("file", file); body.set("revision", String(change.revision)); void act(() => api(`/position-changes/${change.id}/upload`, { method: "POST", body })); }} /></div>
          {showPicker && <div className="pr-picker"><label className="pr-checkbox"><input type="checkbox" checked={allDocuments} disabled={locked} onChange={event => { setAllDocuments(event.target.checked); setDocument(undefined); }} />搜索管理人全部资料（含尚未分类原件）</label><RemoteRecordPicker<Doc> key={String(allDocuments)} path={`/managers/${change.manager_id}/documents${allDocuments ? "" : `?product_id=${change.product_id}&investor_id=${change.investor_id}`}`} label="已有确认单" revision={props.revision} disabled={locked} initialRecord={document} onSelect={setDocument} format={doc => doc.filename} /><Button variant="outline" disabled={locked || !document} onClick={() => document && void act(() => post(`/position-changes/${change.id}/documents`, { revision: change.revision, document_id: document.id }))}>关联所选依据</Button></div>}
        </>}
      </section>
      <ErrorNote error={error} />{message && <p role="status" className="pr-saved">{message}</p>}
      <form id={`review-${change.id}`} className="pr-form" onSubmit={event => { event.preventDefault(); if (locked || !completionReady(change, form)) return; void act(() => post(`/position-changes/${change.id}/complete`, { ...fields, matter_revisions: Object.fromEntries(change.matters.map(item => [item.id, item.revision])) })); }}>
        <div className="pr-section-heading"><h5>核对结论</h5><span className="pr-prefill">已知信息已带入</span></div>
        {editable ? <>
          {missing && <label className="pr-field">未列示原因<select aria-label="未列示原因" disabled={locked} value={form.reason} onChange={event => edit("reason", event.target.value)}><option value="">待核实，请选择核实后的原因</option>{Object.entries(missingReasons).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>}
          <div className="pr-fields"><label className="pr-field"><span>实际业务类型{recognized && !change.business_type && !dirty.kind && <small>确认单识别</small>}</span><select aria-label="实际业务类型" value={form.kind} onChange={event => { edit("kind", event.target.value); if (missing && !event.target.value) edit("day", ""); }} disabled={locked}><option value="">{missing ? "未认定交易 / 待依据核实" : "请选择核实后的业务类型"}</option>{Object.entries(kinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <label className="pr-field"><span>{form.kind === "multiple" ? "最后确认日期（选填）" : "确认日期"}{recognized && !change.confirmation_date && !dirty.day && <small>确认单识别</small>}</span><input aria-label="份额变化确认日期" type="date" value={form.day} onChange={event => edit("day", event.target.value)} disabled={locked || (missing && !form.kind)} />{missing && !change.confirmation_date && !recognized && !dirty.day && <small>默认带入最后已知份额日期，请按确认单核对。</small>}</label></div>
          {isSingleTrade(form.kind) && <section aria-label="同步登记申赎" className="pr-evidence">
            <div className="pr-section-heading"><h5>同步登记{kinds[form.kind]}</h5><span>保存时建立或复用业务记录</span></div>
            <p>业务日期按上方确认单日期登记；确认份额和金额以本笔确认单为准。</p>
            <label className="pr-field"><span>本笔交易确认单</span><select aria-label="本笔交易确认单" disabled={locked} value={form.documentId} onChange={event => {
              const id = event.target.value; const doc = change.documents.find(item => item.document_id === id);
              const record = doc?.recognized.length === 1 ? doc.recognized[0] : undefined;
              edit("documentId", id); edit("units", record?.units || ""); edit("amount", record?.amount || ""); edit("businessRef", record?.business_ref || "");
              if (record) { edit("day", record.confirmation_date); edit("kind", record.business_type); }
            }}><option value="">选择本笔交易的确认单</option>{change.documents.map(doc => <option key={doc.document_id} value={doc.document_id}>{doc.filename}</option>)}</select></label>
            <div className="pr-fields"><label className="pr-field"><span>确认份额（份）</span><input aria-label="确认份额" inputMode="decimal" value={form.units} disabled={locked} placeholder="按确认单填写" onChange={event => edit("units", event.target.value.trim())} /></label>
            <label className="pr-field"><span>确认金额（元）</span><input aria-label="确认金额" inputMode="decimal" value={form.amount} disabled={locked} placeholder="按确认单填写，不能用净值估算" onChange={event => edit("amount", event.target.value.trim())} /></label></div>
            <label className="pr-field"><span>确认单业务编号（有则填写）</span><input aria-label="确认单业务编号" maxLength={150} value={form.businessRef} disabled={locked} onChange={event => edit("businessRef", event.target.value)} /></label>
            <p>识别结果需按原件核对；未识别字段请手工填写。持仓净变化不代替交易确认份额。</p>
          </section>}
          <p className="pr-fact-summary"><span>事实摘要 · 自动带入</span>{factSummary(change)}</p>
          <label className="pr-field"><span>核实结论（选填）<small>可补充核实结果或跟进说明</small></span><textarea aria-label="份额变化核对说明" rows={2} maxLength={2000} value={form.notes} placeholder={missing ? "例如：已向托管核实为表格漏列，依据见已关联文件。" : "可补充核对结果或需要继续跟进的事项"} onChange={event => edit("notes", event.target.value)} disabled={locked} /></label>
        </> : <div className="pr-completed"><p>{missingReasons[change.missing_reason || ""] || kinds[change.business_type || ""] || "核对记录"}{change.confirmation_date && ` · ${change.confirmation_date}`}</p><p>{factSummary(change)}</p><p>{change.notes || "未填写补充说明"}</p></div>}
      </form>
      <details className="pr-more"><summary>关联已有申赎 <span>（选填{change.matters.length ? ` · 已关联 ${change.matters.length} 笔` : ""}）</span></summary>
        <p>这里选择申赎业务记录；已挂接的确认单会带入上方“确认依据”。直接查找确认单，请使用“选择已有资料”。</p>
        {change.matters.map(item => <div className="pr-linked-matter" key={item.id}><span>{kinds[item.business_type]} · {item.confirmation_date || "日期待补"} · {item.confirmed_shares ? shareAmount(item.confirmed_shares) + " 份" : "份额待补"} · {item.confirmed_amount ?? "金额待补"} 元</span>{editable && <Button variant="ghost" disabled={locked} onClick={() => void act(() => post(`/position-changes/${change.id}/matters/${item.id}/remove`, { revision: change.revision }))}>移除申赎关联</Button>}</div>)}
        {editable && <><RemoteRecordPicker<BusinessMatter> path={`/managers/${change.manager_id}/business-matters?product_id=${change.product_id}&investor_id=${change.investor_id}`} label="已有申赎" revision={props.revision} disabled={locked} initialRecord={matter} onSelect={setMatter} format={item => `${item.investor_name} · ${kinds[item.business_type]} · ${item.confirmation_date || item.application_date || "日期待补"} · ${item.external_business_ref || item.id.slice(0, 8)}`} /><Button variant="outline" disabled={locked || !matter} onClick={() => matter && void act(() => post(`/position-changes/${change.id}/matters`, { revision: change.revision, matter_id: matter.id, matter_revision: matter.revision }))}>关联该申赎</Button><p>移除申赎关联后，确认依据仍保留；办结本提醒不会关闭原申赎的其他跟进。</p></>}
      </details>

    </div>
    <footer className="pr-footer"><span>{hasUnsaved ? "有未保存的填写 · " : ""}办结保存核对结果及对应申赎，不重复增减持仓。</span>{editable && <div><Button variant="outline" disabled={locked} onClick={() => void act(() => post(`/position-changes/${change.id}/draft`, fields), true)}>保存待跟进</Button><Button type="submit" form={`review-${change.id}`} disabled={locked || !completionReady(change, form)}>{busy ? "正在保存…" : isSingleTrade(form.kind) ? "保存核对及申赎记录" : "核对无误并办结"}</Button></div>}</footer>
    </div>
    {preview && props.canDownload && <aside ref={previewPanel} className="pr-document-preview" id={`pr-preview-${change.id}`} aria-label="原件预览">
      <header><div><strong>原件预览</strong><p aria-live="polite">{preview.filename}</p></div><Button variant="ghost" size="icon-sm" aria-label="关闭原件预览" onClick={() => { setPreview(undefined); previewTrigger.current?.focus({ preventScroll: true }); }}><X size={18} /></Button></header>
      <div className="pr-preview-actions"><a href={`/api/documents/${preview.id}/download`}>下载原件</a><a href={`/api/documents/${preview.id}/preview`} target="_blank" rel="noopener noreferrer">单独打开预览 ↗</a></div>
      <DocumentPreview document={preview} title={`原件预览：${preview.filename}`} />
    </aside>}
  </section>;
}
