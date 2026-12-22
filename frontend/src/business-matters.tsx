import { SimpleUpload } from "./components/simple-upload";
import { EvidencePreview } from "./components/evidence-preview";
import { useEffect, useState } from "react";
import { Download, FileText, Link2, Plus, RefreshCw } from "lucide-react";

import {
  downloadFile,
  number,
  post,
  put,
  timestamp,
  useResource,
  type BusinessMatter,
  type BusinessMatterDetail,
  type Doc,
  type InvestorShareLedger,
  type MailItem,
  type Product,
  type Investor,
} from "./api";
import { Input } from "./components/ui/input";
import { Button } from "./components/ui/button";
import { Empty, ErrorNote, PageTitle, Status } from "./components/workspace-primitives";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "./components/ui/table";
import { businessMatterTerminal } from "./business-matter";
import { useDebouncedValue, useQueryResource, type RecordPage } from "./query-resource";
import { RemoteRecordPicker } from "./components/remote-record-picker";

const typeLabels: Record<string, string> = { subscription: "认购", purchase: "申购", redemption: "赎回" };
const statusColors = { pending: "open", completed: "completed", cancelled: "archived" };
const workLabels: Record<string, string> = { pending: "待跟进", completed: "已办结", cancelled: "已取消" };
const roleLabels: Record<string, string> = {
  application: "申请单", acceptance: "受理材料", confirmation: "确认单",
  payment: "付款凭证", refund: "退款凭证", other: "其他证据",
};

function displayValue(value: string | null, fallback = "—") {
  if (value == null || value === "") return fallback;
  const precision = value.split(".")[1]?.replace(/0+$/, "").length || 0;
  return number(value, Math.max(2, precision));
}

export function BusinessMatterWorkspace({
  managerId,
  revision,
  products,
  investors,
  canWrite,
  canDownload,
  selectedId,
  onSelect,
  onCreate,
  onEdit,
  onChanged,
}: {
  managerId: string;
  revision: number;
  products: Product[];
  investors: Investor[];
  canWrite: boolean;
  canDownload: boolean;
  selectedId: string;
  onSelect: (id: string) => void;
  onCreate: (productId: string, investorId: string, type?: BusinessMatter["business_type"]) => void;
  onEdit: (matter: BusinessMatter) => void;
  onChanged: () => void;
}) {
  const [localRevision, setLocalRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [showUpload, setShowUpload] = useState(false), [uploading, setUploading] = useState(false);
  const [search, setSearch] = useState("");
  const [productId, setProductId] = useState("");
  const [investorId, setInvestorId] = useState("");
  const [workStatus, setWorkStatus] = useState("");
  const [businessType, setBusinessType] = useState<BusinessMatter["business_type"] | "">("");
  const [evidenceOpen, setEvidenceOpen] = useState(false);
  const [page, setPage] = useState(0);
  const query = useDebouncedValue(search.trim());
  const params = new URLSearchParams({ paginated: "true", limit: "50", offset: String(page * 50), q: query });
  if (productId) params.set("product_id", productId);
  if (investorId) params.set("investor_id", investorId);
  if (workStatus) params.set("work_status", workStatus);
  if (businessType) params.set("business_type", businessType);
  const listState = useQueryResource<RecordPage<BusinessMatter>>(`/managers/${managerId}/business-matters?${params}`, revision + localRevision);
  const matters = listState.data?.items || [];
  const loading = listState.loading || query !== search.trim();
  // Pin the detail by ID. Pagination and polling must not replace the open record.
  useEffect(() => { if (!selectedId && matters[0]) onSelect(matters[0].id); }, [selectedId, matters, onSelect]);
  useEffect(() => {
    if (listState.data && page > 0 && page * 50 >= listState.data.total) setPage(Math.max(0, Math.ceil(listState.data.total / 50) - 1));
  }, [listState.data, page]);
  const detailState = useQueryResource<BusinessMatterDetail>(selectedId ? `/business-matters/${selectedId}` : null, revision + localRevision);
  const detail = detailState.data;
  const editable = Boolean(detail && detail.work_status === "pending" && !businessMatterTerminal(detail.status));
  const ledgerState = useResource<InvestorShareLedger>(
    detail && canWrite && editable && evidenceOpen ? `/investors/${detail.investor_id}/share-events?product_id=${encodeURIComponent(detail.product_id)}` : null,
    revision + localRevision,
  );

  useEffect(() => {
    setMessage("");
    setShowUpload(false);
    setEvidenceOpen(false);
  }, [selectedId]);

  async function mutate(work: () => Promise<unknown>, success: string) {
    if (busy || uploading) return;
    setBusy(true);
    setMessage("");
    try {
      await work();
      setMessage(success);
      setLocalRevision(value => value + 1);
    } catch (caught) {
      setMessage((caught as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function changeWorkStatus(status: "pending" | "completed" | "cancelled", explanation?: string) {
    if (!detail) return;
    await mutate(() => put(`/business-matters/${detail.id}/work-status`, {
      revision: detail.revision, work_status: status, exception_explanation: explanation,
    }), "跟进状态已更新。");
  }

  function removeLink(kind: "documents" | "mails" | "share-events", linkId: string) {
    if (!detail) return;
    const reason = window.prompt("请说明解除错误关联的原因（将写入时间线）");
    if (!reason?.trim()) return;
    void mutate(
      () => post(`/business-matters/${detail.id}/${kind}/${linkId}/remove`, {
        revision: detail.revision,
        reason: reason.trim(),
      }),
      "关联已解除，原记录仍在时间线中保留。",
    );
  }

  function createEvidencePackage() {
    if (!detail) return;
    const note = window.prompt("证据包备注（可留空）", "");
    if (note === null) return;
    void mutate(
      () => post(`/business-matters/${detail.id}/evidence-packages`, {
        revision: detail.revision,
        note: note.trim(),
      }),
      "单笔业务证据包已按当前资料版本冻结。",
    );
  }

  return <>
    <PageTitle eyebrow="SUBSCRIPTION & REDEMPTION" title="申赎业务记录" text="办结仅表示内部跟进结束。托管确认与资金到账请分别核对凭证。">
      {canWrite && <Button disabled={busy || uploading} onClick={() => onCreate(productId, investorId, businessType || undefined)}><Plus />添加业务记录</Button>}
    </PageTitle>
    <ErrorNote error={listState.error || detailState.error} />
    <div className="business-matter-layout">
      <section className="panel business-matter-list">
        <div className="panel-head"><div><h2>业务事项</h2><p>按最近变更排序</p></div><span className="muted">共 {listState.data?.total ?? "—"} 笔</span></div>
        <div className="live-form" aria-label="筛选申赎记录">
          <Input aria-label="搜索申赎记录" placeholder="搜索产品、投资者或业务编号" maxLength={200} value={search} onChange={event => { setSearch(event.target.value); setPage(0); }} />
          <select aria-label="申赎产品筛选" value={productId} onChange={event => { setProductId(event.target.value); setPage(0); }}><option value="">全部产品</option>{products.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>
          <select aria-label="申赎投资者筛选" value={investorId} onChange={event => { setInvestorId(event.target.value); setPage(0); }}><option value="">全部投资者</option>{investors.map(item => <option key={item.id} value={item.id}>{item.display_name}</option>)}</select>
          <select aria-label="申赎跟进状态筛选" value={workStatus} onChange={event => { setWorkStatus(event.target.value); setPage(0); }}><option value="">全部跟进状态</option>{Object.entries(workLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select>
          <select aria-label="申赎类型筛选" value={businessType} onChange={event => { setBusinessType(event.target.value as typeof businessType); setPage(0); }}><option value="">全部业务类型</option>{Object.entries(typeLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select>
        </div>
        {matters.length && !loading ? <div className="business-matter-cards">
          {matters.map((matter) => <button key={matter.id} className={selectedId === matter.id ? "current" : ""} disabled={busy || uploading} onClick={() => { onSelect(matter.id); setShowUpload(false); }}>
            <div><strong>{typeLabels[matter.business_type]} · {matter.investor_name}</strong><Status state={statusColors[matter.work_status]} text={workLabels[matter.work_status]} /></div>
            <span>{matter.product_name} · {matter.share_name || "未细分份额"}</span>
            <small>{matter.external_business_ref || "未提供业务编号"} · {matter.confirmation_date || "尚无确认日期"}</small>
            {matter.warnings.length > 0 && <em>{matter.warnings.length} 项差异 · {matter.exception_explanation?.trim() ? "已填写说明" : "待说明"}</em>}
          </button>)}
        </div> : <Empty title={loading ? "正在读取业务事项…" : "还没有业务事项"} text="可调整筛选，或从产品、投资者、资料入口建立业务记录。" />}
        <div className="row-actions"><Button variant="ghost" disabled={loading || !page} onClick={() => setPage(value => value - 1)}>上一页</Button><span>第 {page + 1} 页 · 共 {Math.max(1, Math.ceil((listState.data?.total || 0) / 50))} 页</span><Button variant="ghost" disabled={loading || !listState.data || (page + 1) * 50 >= listState.data.total} onClick={() => setPage(value => value + 1)}>下一页</Button></div>
      </section>

      <section className="panel business-matter-detail">
        {!detail ? <Empty title={detailState.loading ? "正在读取事项…" : "请选择业务事项"} text="右侧将显示字段、证据和完整时间线。" /> : <>
          <header className="business-matter-heading">
            <div><span>{typeLabels[detail.business_type]} · {detail.product_name}</span><h2>{detail.investor_name}</h2><p>{detail.share_name || "未细分份额"} · {detail.external_business_ref || "未提供业务编号"}</p></div>
            <div className="row-actions"><Status state={statusColors[detail.work_status]} text={workLabels[detail.work_status]} />{canWrite && editable && <Button disabled={busy || uploading} variant="outline" onClick={() => onEdit(detail)}>编辑记录</Button>}</div>
          </header>

          {!loading && listState.data && !matters.some(matter => matter.id === detail.id) && <p role="status" className="inline-note">当前详情不在左侧本页中，请核对产品、投资者和业务编号后再操作。</p>}
          {detail.warnings.length > 0 && <div className="business-warning-list">{detail.warnings.map((warning) => <p key={warning.code}>{warning.message}{warning.related_ids?.length ? `（关联 ${warning.related_ids.length} 笔）` : ""}</p>)}</div>}
          {message && <p className="inline-note" role="status">{message}</p>}

          <dl className="business-matter-fields">
            <div><dt>申请日期</dt><dd>{detail.application_date || "尚未记录"}</dd></div>
            <div><dt>关联开放日</dt><dd>{detail.open_date || "暂未关联"}</dd></div>
            <div><dt>确认日期</dt><dd>{detail.confirmation_date || "材料尚未提供"}{!detail.confirmation_date && detail.expected_confirmation_date && <small> · 规则预计 {detail.expected_confirmation_date}</small>}</dd></div>
            <div><dt>付款 / 退款日期</dt><dd>{detail.payment_date || "尚未记录"}{!detail.payment_date && detail.expected_payment_date && <small> · 规则预计 {detail.expected_payment_date}</small>}</dd></div>
            <div><dt>申请金额</dt><dd>{displayValue(detail.requested_amount, "尚未记录")}</dd></div>
            <div><dt>受理日期</dt><dd>{detail.accepted_date || "尚未记录"}</dd></div>
            <div><dt>确认金额</dt><dd>{displayValue(detail.confirmed_amount, "材料尚未提供")}</dd></div>
            <div><dt>确认份额 / 费用</dt><dd>{displayValue(detail.confirmed_shares)} / {displayValue(detail.fee_amount)}</dd></div>
            <div><dt>差异说明</dt><dd>{detail.exception_explanation || "无"}</dd></div>
            <div><dt>备注</dt><dd>{detail.notes || "无"}</dd></div>
          </dl>

          {canWrite && !businessMatterTerminal(detail.status) && (editable ?
            <form key={`finish-${detail.id}-${detail.revision}`} className="live-form" onSubmit={event => {
              event.preventDefault();
              const explanation = new FormData(event.currentTarget).get("explanation");
              void changeWorkStatus("completed", explanation === null ? undefined : String(explanation).trim());
            }}>
              {detail.warnings.length > 0 && !detail.exception_explanation?.trim() &&
                <label>办结前请说明差异或重复原因
                  <textarea name="explanation" required maxLength={4000} rows={2} placeholder="核实后填写，说明与办结记录一并保存" />
                </label>}
              <div className="row-actions">
                <Button type="submit" disabled={busy || uploading || detailState.loading || !!detailState.error}>
                  {detail.warnings.length && !detail.exception_explanation?.trim() ? "保存说明并办结" : "标记办结"}
                </Button>
                <Button type="button" disabled={busy || uploading} variant="ghost" onClick={() => void changeWorkStatus("cancelled")}>取消跟进</Button>
                <Button type="button" disabled={busy || uploading} variant="outline" onClick={() => setShowUpload(!showUpload)}>上传资料</Button>
              </div>
            </form> :
            <Button disabled={busy || uploading} variant="outline" onClick={() => void changeWorkStatus("pending")}>恢复跟进</Button>)}
          <p className="muted">办结仅表示工作跟进结束。确认日期、金额、份额和到账情况以实际材料为准。</p>
          {showUpload && editable && <SimpleUpload key={`upload-${detail.id}`} managerId={managerId} products={[]} investors={[]} uploadUrl={`/business-matters/${detail.id}/upload`} onBusyChange={setUploading} onSaved={onChanged} done={() => setShowUpload(false)} />}
          {detail.documents.length > 0 && <EvidencePreview key={`preview-${detail.id}`} documents={[...detail.documents].sort((a, b) => Number(b.evidence_role === "confirmation") - Number(a.evidence_role === "confirmation")).map(link => ({ id: link.document_id, filename: link.filename }))} canDownload={canDownload} />}
          <details className="optional-fields" key={`evidence-${detail.id}`} onToggle={event => setEvidenceOpen(event.currentTarget.open)}><summary>添加已有资料 / 查看来源邮件与份额流水</summary>
          <ErrorNote error={ledgerState.error} />
          <div className="business-evidence-grid">
            <section><h3>资料证据 <small>{detail.documents.length}</small></h3>
              {detail.documents.map((link) => <div className="business-evidence-row" key={link.id}><FileText size={15} /><span><strong>{roleLabels[link.evidence_role]}</strong>{link.filename}</span>{canDownload && <a href={`/api/documents/${link.document_id}/download`} aria-label={`下载 ${link.filename}`}><Download size={14} /></a>}{canWrite && editable && <button onClick={() => removeLink("documents", link.id)}>解除</button>}</div>)}
              {canWrite && editable && <form onSubmit={(event) => { event.preventDefault(); const form = new FormData(event.currentTarget); void mutate(() => post(`/business-matters/${detail.id}/documents`, { revision: detail.revision, document_id: String(form.get("document_id")), evidence_role: String(form.get("evidence_role")) }), "资料已关联。"); }}><RemoteRecordPicker<Doc> key={`document-picker-${detail.id}`} path={`/managers/${managerId}/documents`} name="document_id" label="资料原件" format={document => document.canonical_name || document.title || document.filename} revision={revision + localRevision} disabled={busy || uploading} /><select name="evidence_role" defaultValue="other">{Object.entries(roleLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select><Button type="submit" variant="outline" disabled={busy || uploading}><Link2 />关联</Button></form>}
            </section>
            <section><h3>邮件依据 <small>{detail.mails.length}</small></h3>
              {detail.mails.map((link) => <div className="business-evidence-row" key={link.id}><span><strong>{link.subject}</strong>{link.sender || "发件人待补"} · {timestamp(link.received_at)}</span>{canWrite && editable && <button onClick={() => removeLink("mails", link.id)}>解除</button>}</div>)}
              {canWrite && editable && <form onSubmit={(event) => { event.preventDefault(); const form = new FormData(event.currentTarget); void mutate(() => post(`/business-matters/${detail.id}/mails`, { revision: detail.revision, mail_item_id: String(form.get("mail_item_id")) }), "邮件已关联。"); }}><RemoteRecordPicker<MailItem> key={`mail-picker-${detail.id}`} path={`/managers/${managerId}/mail-items`} name="mail_item_id" label="归档邮件" format={mail => `${mail.title} · ${mail.sender || "发件人待补"}`} revision={revision + localRevision} disabled={busy || uploading} /><Button type="submit" variant="outline" disabled={busy || uploading}><Link2 />关联</Button></form>}
            </section>
            <section><h3>份额流水 <small>{detail.share_events.length}</small></h3>
              {detail.share_events.map((link) => <div className="business-evidence-row" key={link.id}><span><strong>{link.event.evidence_stage === "confirmation" ? "确认流水" : "业务流水"}</strong>{link.event.confirmation_date || link.event.application_date || "日期待补"} · {link.event.units_delta || "份额待补"}</span>{canWrite && editable && <button onClick={() => removeLink("share-events", link.id)}>解除</button>}</div>)}
              {canWrite && editable && <form onSubmit={(event) => { event.preventDefault(); const form = new FormData(event.currentTarget); void mutate(() => post(`/business-matters/${detail.id}/share-events`, { revision: detail.revision, share_event_id: String(form.get("share_event_id")) }), "份额流水已关联。"); }}><select name="share_event_id" required defaultValue=""><option value="" disabled>选择同一投资者和产品的流水</option>{(ledgerState.data?.events || []).map((event) => <option key={event.id} value={event.id}>{event.confirmation_date || event.application_date || "日期待补"} · {event.event_type} · {event.units_delta || "份额待补"}</option>)}</select><Button type="submit" variant="outline" disabled={busy || uploading}><Link2 />关联</Button></form>}
            </section>
          </div>

          </details>
          <details className="optional-fields"><summary>处理记录与导出</summary>
          <section className="business-timeline"><div className="panel-head"><div><h3>操作记录</h3><p>字段、状态和证据关系均按发生顺序保留</p></div><div className="row-actions">{canWrite && canDownload && (detail.documents.length > 0 || detail.mails.length > 0) && <Button variant="outline" disabled={busy || uploading} onClick={createEvidencePackage}><FileText />生成证据包</Button>}{canDownload && <Button variant="outline" onClick={() => void downloadFile(`/business-matters/${detail.id}/timeline.csv`, `business-matter-${detail.id}.csv`)}><Download />导出时间线</Button>}</div></div>
            {detail.packages.length > 0 && <div className="business-package-list">{detail.packages.map((item) => <div key={item.id}><span><strong>{item.filename}</strong><small>{item.item_count} 份原件 · {timestamp(item.created_at)}{item.note ? ` · ${item.note}` : ""}</small></span><Button variant="ghost" onClick={() => void downloadFile(item.download_url, item.filename)}><Download size={14} />下载</Button></div>)}</div>}
            <Table><TableHeader><TableRow><TableHead>时间</TableHead><TableHead>操作人</TableHead><TableHead>事件</TableHead><TableHead>说明</TableHead></TableRow></TableHeader><TableBody>{detail.timeline.map((entry) => <TableRow key={entry.id}><TableCell>{timestamp(entry.occurred_at)}</TableCell><TableCell>{entry.actor_name || "系统"}</TableCell><TableCell>{entry.event_type}</TableCell><TableCell><code>{JSON.stringify(entry.details)}</code></TableCell></TableRow>)}</TableBody></Table>
          </section>
          </details>
          <div className="table-footer"><span>操作记录自动保存</span><Button variant="ghost" onClick={() => setLocalRevision((value) => value + 1)}><RefreshCw size={14} />刷新</Button></div>
        </>}
      </section>
    </div>
  </>;
}
