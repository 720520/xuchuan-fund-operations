import { useEffect, useRef, useState } from "react";
import { useDebouncedValue } from "./query-resource";
import { Download, Plus } from "lucide-react";
import { downloadFile, post, put, useResource, timestamp, type AccountOpeningBatch, type DocPage, type Investor, type Product } from "./api";
import { Button } from "./components/ui/button";
import { Input } from "./components/ui/input";
import { Empty, ErrorNote, PageTitle } from "./components/workspace-primitives";
import { SimpleUpload } from "./components/simple-upload";
import { EvidencePreview } from "./components/evidence-preview";

type Export = { id: string; filename: string; created_at: string; item_count: number; download_url: string };
type Folder = { id: string; product_id: string; product_name: string; title: string; notes: string; revision: number; document_ids: string[]; documents: { id: string; filename: string }[]; exports: Export[] };

export function AccountOpeningWorkspace({ managerId, revision, initialBatchId, products, investors, canWrite, canDownload, onChanged }: {
  managerId: string; revision: number; initialBatchId?: string; products: Product[]; investors: Investor[]; canWrite: boolean; canDownload: boolean; onChanged: () => void;
}) {
  const [selectedId, setSelectedId] = useState("");
  const [busy, setBusy] = useState(false), [uploading, setUploading] = useState(false), [showUpload, setShowUpload] = useState(false);
  const [error, setError] = useState(""), [search, setSearch] = useState("");
  const [showPicker, setShowPicker] = useState(false), [chosen, setChosen] = useState<string[]>([]);
  const [historyOpen, setHistoryOpen] = useState(Boolean(initialBatchId));
  const targetBatch = useRef<HTMLDetailsElement>(null);
  const [copiedBatch, setCopiedBatch] = useState("");
  const term = useDebouncedValue(search.trim());
  const [filePage, setFilePage] = useState(0);
  const state = useResource<Folder[]>(`/managers/${managerId}/opening-folders`, revision);
  const fileParams = new URLSearchParams({ paginated: "true", limit: "50", offset: String(filePage * 50), q: term });
  const documentsState = useResource<DocPage>(showPicker ? `/managers/${managerId}/documents?${fileParams}` : null, revision);
  const history = useResource<AccountOpeningBatch[]>(historyOpen ? `/managers/${managerId}/account-opening/batches` : null, revision);
  const folders = state.data || [], folder = folders.find(item => item.id === selectedId) || folders[0];
  const disabled = busy || uploading || state.loading;
  const changed = onChanged;
  useEffect(() => {
    if (initialBatchId && targetBatch.current && !copiedBatch) {
      targetBatch.current.open = true;
      targetBatch.current.scrollIntoView({ block: "center" });
    }
  }, [history.data, initialBatchId, copiedBatch]);
  async function run(work: () => Promise<unknown>, refresh = true) {
    if (disabled) return;
    setBusy(true); setError("");
    try { await work(); if (refresh) changed(); } catch (caught) { setError((caught as Error).message); }
    finally { setBusy(false); }
  }
  async function save(ids: string[], title = folder.title, notes = folder.notes) {
    return put(`/opening-folders/${folder.id}`, { revision: folder.revision, title, notes, document_ids: ids });
  }
  return <>
    <PageTitle eyebrow="OPENING FILES" title="开户资料包" text="选择产品，添加文件，需要时直接下载打包。缺件可先保存，稍后补充。" />
    <ErrorNote error={error || state.error} />
    {canWrite && <form className="panel opening-batch-create" onSubmit={event => {
      event.preventDefault(); const form = event.currentTarget, data = new FormData(form);
      void run(async () => {
        const created = await post<Folder>(`/managers/${managerId}/opening-folders`, { product_id: data.get("product_id"), title: String(data.get("title") || "").trim() || "开户资料" });
        setSelectedId(created.id); setShowUpload(false); setShowPicker(false); form.reset();
      });
    }}>
      <select name="product_id" aria-label="开户产品" required defaultValue=""><option value="" disabled>选择产品</option>{products.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>
      <Input name="title" aria-label="资料夹名称" placeholder="资料夹名称（选填）" maxLength={200} />
      <Button disabled={disabled} type="submit"><Plus size={16} />新建资料夹</Button>
    </form>}
    <div className="opening-workspace">
      <section className="panel opening-batch-list"><div className="panel-head"><h2>资料夹</h2></div>
        {folders.length ? <div className="compact-list">{folders.map(item => <button key={item.id} disabled={busy || uploading} className={folder?.id === item.id ? "current" : ""} onClick={() => { setSelectedId(item.id); setShowUpload(false); setShowPicker(false); setError(""); }}><strong>{item.title}</strong><small>{item.product_name} · {item.documents.length} 份文件</small></button>)}</div> : <Empty title={state.loading ? "正在读取…" : "还没有资料夹"} text="选择产品即可建立，无需维护模板或分类。" />}
      </section>
      <section className="panel opening-batch-detail">
        {folder && <>
          <div className="panel-head"><div><h2>{folder.title}</h2><p>{folder.product_name} · {folder.documents.length} 份文件</p></div>
            <div className="row-actions">{canWrite && <><Button disabled={disabled} variant="outline" onClick={() => setShowUpload(!showUpload)}>上传文件</Button><Button disabled={disabled} variant="outline" onClick={() => { setChosen([]); setFilePage(0); setShowPicker(!showPicker); }}>从档案添加</Button></>}
              {canWrite && canDownload && <Button disabled={disabled || !folder.documents.length} onClick={() => void run(async () => {
                const exported = await post<Export>(`/opening-folders/${folder.id}/exports`, { revision: folder.revision });
                // Refresh history even if the subsequent browser download fails.
                changed(); await downloadFile(exported.download_url, exported.filename);
              }, false)}><Download size={16} />下载资料包</Button>}
            </div>
          </div>
          {showUpload && <SimpleUpload key={`upload-${folder.id}`} managerId={managerId} products={products} investors={investors} initialProductId={folder.product_id} uploadUrl={`/opening-folders/${folder.id}/upload`} onSaved={changed} onBusyChange={setUploading} done={() => setShowUpload(false)} />}
          {showPicker && <div className="opening-file-picker">
            <Input aria-label="搜索档案文件" placeholder="搜索文件名" value={search} onChange={event => { setSearch(event.target.value); setFilePage(0); }} />
            <ErrorNote error={documentsState.error} />
            <div className="opening-file-options">{(documentsState.data?.items || []).filter(doc => !folder.document_ids.includes(doc.id)).map(doc => <label className="check-line" key={doc.id}><input type="checkbox" checked={chosen.includes(doc.id)} onChange={event => setChosen(items => event.target.checked ? [...items, doc.id] : items.filter(id => id !== doc.id))} />{doc.filename}</label>)}</div>
            {documentsState.loading && <p>正在读取档案…</p>}
            {documentsState.data?.total === 0 && <p className="muted">没有找到文件，可更换搜索词或直接上传。</p>}
            <div className="row-actions"><Button variant="ghost" disabled={disabled || documentsState.loading || filePage === 0} onClick={() => setFilePage(value => value - 1)}>上一页</Button><span>第 {filePage + 1} 页 · 共 {documentsState.data?.total ?? 0} 份</span><Button variant="ghost" disabled={disabled || documentsState.loading || !documentsState.data || (filePage + 1) * 50 >= documentsState.data.total} onClick={() => setFilePage(value => value + 1)}>下一页</Button></div>
            <Button disabled={disabled || !chosen.length} onClick={() => void run(async () => { await save([...folder.document_ids, ...chosen]); setShowPicker(false); setChosen([]); })}>添加所选文件（{chosen.length}）</Button>
          </div>}
          <div className="compact-list">{folder.documents.map(doc => <div className="business-evidence-row" key={doc.id}><span>{doc.filename}</span>{canDownload && <Button variant="ghost" disabled={busy} onClick={() => void run(() => downloadFile(`/documents/${doc.id}/download`, doc.filename), false)}>下载</Button>}{canWrite && <Button disabled={disabled} variant="ghost" onClick={() => void run(() => save(folder.document_ids.filter(id => id !== doc.id)))}>移出资料夹</Button>}</div>)}</div>
          {!folder.documents.length && <p className="muted">资料夹已保存。可以上传文件或从档案添加，缺件不影响保存。</p>}
          {folder.documents.length > 0 && <EvidencePreview key={`preview-${folder.id}`} documents={folder.documents} canDownload={canDownload} />}
          {canWrite && <details className="optional-fields"><summary>名称与缺件备注（选填）</summary><form key={`${folder.id}-${folder.revision}`} className="live-form" onSubmit={event => {
            event.preventDefault(); const data = new FormData(event.currentTarget);
            void run(() => save(folder.document_ids, String(data.get("title")), String(data.get("notes") || "")));
          }}><Input name="title" aria-label="修改资料夹名称" required maxLength={200} defaultValue={folder.title} /><textarea name="notes" aria-label="缺件备注" rows={3} maxLength={4000} defaultValue={folder.notes} placeholder="例如：营业执照待补，下周联系托管" /><Button disabled={disabled} type="submit">保存</Button></form></details>}
          {!canWrite && folder.notes && <p>{folder.notes}</p>}
          {folder.exports.length > 0 && <details className="optional-fields"><summary>历史下载记录（{folder.exports.length}）</summary>{folder.exports.map(item => <div className="business-evidence-row" key={item.id}><span>{timestamp(item.created_at)} · {item.item_count} 份文件</span>{canDownload && <Button variant="ghost" disabled={disabled} onClick={() => void run(() => downloadFile(item.download_url, item.filename))}>下载当时的资料包</Button>}</div>)}</details>}
        </>}
      </section>
    </div>
    <details className="panel optional-fields" open={historyOpen} onToggle={event => setHistoryOpen(event.currentTarget.open)}><summary>旧版开户清单与资料包</summary><ErrorNote error={history.error} />
      {history.loading && <p>正在读取历史记录…</p>}{history.data?.length === 0 && <p className="muted">暂无旧版记录。</p>}
      {history.data && initialBatchId && !history.data.some(item => item.id === initialBatchId) && <p role="alert">未找到待办对应的历史清单，请刷新核对。</p>}
      {history.data?.map(batch => <details className="optional-fields" key={batch.id} ref={batch.id === initialBatchId ? targetBatch : undefined}><summary>{batch.product.name} · {batch.account_type} · {batch.custodian.name}</summary>
        <ul>{batch.items.map(item => <li key={item.id}>{item.label}：{item.version?.filename || "尚未添加"}</li>)}</ul>
        {canWrite && <Button disabled={disabled || copiedBatch === batch.id} variant="outline" onClick={() => void run(async () => {
          const created = await post<Folder>(`/managers/${managerId}/opening-folders`, { product_id: batch.product_id, title: batch.account_type,
            document_ids: [...new Set(batch.items.filter(item => item.selected_version_id && item.version).map(item => item.version!.document_id))],
            notes: `来自旧版开户清单。待补资料：${batch.items.filter(item => !item.selected_version_id).map(item => item.label).join("、") || "无"}` });
          setSelectedId(created.id); setShowUpload(false); setShowPicker(false); setCopiedBatch(batch.id); setHistoryOpen(false);
        })}>复制已选文件到新资料夹</Button>}
        {batch.packages.map(item => <div className="business-evidence-row" key={item.id}><span>第 {item.round_no} 次资料包 · {timestamp(item.created_at)}</span>{canDownload && <Button variant="ghost" disabled={disabled} onClick={() => void run(() => downloadFile(item.download_url, `${batch.account_type}-${item.round_no}.zip`), false)}>下载</Button>}</div>)}
        {batch.feedback.map(item => <p key={item.id}>{timestamp(item.created_at)} · {item.content}</p>)}
      </details>)}
    </details>
  </>;
}
