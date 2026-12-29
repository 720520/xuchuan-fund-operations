import { useEffect, useState } from "react";
import { Download, FileText, Upload } from "lucide-react";
import { sourceLabel, timestamp, useResource, type Doc, type DocPage, type LogicalMaterialDetail } from "../api";
import { materialVerificationLabel } from "../material-version";
import { materialCategoryLabel, materialCategoryOf } from "./material-documents";
import { DocumentPreview } from "./document-preview";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "./ui/dialog";
import { Empty, ErrorNote } from "./workspace-primitives";

const collections = [["common", "常用资料"], ["all", "全部"], ["contracts", "合同与备案"], ["accounts", "托管与账户"], ["reports", "报告与公告"], ["investor_shares", "投资者份额"]] as const;
const pageSize = 10;

export function DocumentDetail({ document, canDownload, canReview, revision, onReview, canDownloadPackage }: {
  document: Doc; canDownload: boolean; canReview: boolean; canDownloadPackage?: boolean; revision: number; onReview: (document: Doc) => void;
}) {
  const history = useResource<LogicalMaterialDetail>(document.logical_material_id ? `/logical-materials/${document.logical_material_id}` : null, revision);
  const [versionId, setVersionId] = useState(document.material_version_id || "");
  const version = history.data?.versions.find(item => item.id === versionId);
  const file = version ? { id: version.document_id, filename: version.filename } : document;
  return <div className="product-document-detail">
    <dl className="product-document-facts">
      <div><dt>来源</dt><dd>{sourceLabel(version?.source_type || document.source)}{file.id === document.id && document.uploader_name && ` · ${document.uploader_name}`}</dd></div>
      <div><dt>保存时间</dt><dd>{timestamp(version?.received_at || document.received_at)}</dd></div>
      <div><dt>有效期</dt><dd>{(version ? version.valid_from : document.valid_from) || "未注明"} 至 {(version ? version.valid_until : document.valid_until) || "未注明"}</dd></div>
      <div><dt>核验状态</dt><dd>{materialVerificationLabel(version?.verification_status || document.verification_status)}</dd></div>
    </dl>
    {file.id === document.id && document.metadata_json.archive_document_id && <p className="product-notes-text">
      解压来源 · {document.metadata_json.archive_member_path}
      {canDownload && canDownloadPackage && <> · <a className="text-link" href={`/api/documents/${document.metadata_json.archive_document_id}/download`}>下载原压缩包</a></>}
    </p>}
    {file.id === document.id && document.notes && <p className="product-notes-text">{document.notes}</p>}
    <ErrorNote error={history.error} />
    {history.loading && document.logical_material_id && <p className="muted">正在读取版本记录…</p>}
    {history.data && history.data.versions.length > 1 && <label className="product-version-picker">历史版本<select value={versionId} onChange={event => setVersionId(event.target.value)}>{history.data.versions.map(item => <option key={item.id} value={item.id}>V{item.version_no} · {timestamp(item.received_at)} · {materialVerificationLabel(item.verification_status)} · {item.filename}</option>)}</select></label>}
    <div className="product-document-toolbar"><span>{file.filename}</span><div className="row-actions">{canReview && file.id === document.id && <Button variant="outline" onClick={() => onReview(document)}>归属 / 核验</Button>}{canDownload && <a className="text-link" href={`/api/documents/${file.id}/download`}><Download size={14} />下载原件</a>}</div></div>
    {canDownload ? <div className="document-preview"><DocumentPreview document={file} title={`预览 ${file.filename}`} /></div> : <p className="muted">当前账号没有原件查看权限。</p>}
  </div>;
}

export function ProductDocuments({ productId, managerId, revision, canWrite, canDownload, canReadInvestors, canManageInvestors, onUpload, onReview }: {
  productId: string; managerId: string; revision: number; canWrite: boolean; canDownload: boolean;
  canReadInvestors: boolean; canManageInvestors: boolean; onUpload: () => void; onReview: (document: Doc) => void;
}) {
  const [collection, setCollection] = useState<string>("common");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const [selected, setSelected] = useState<Doc | null>(null);
  useEffect(() => { const timer = setTimeout(() => { setQuery(search); setPage(0); }, 250); return () => clearTimeout(timer); }, [search]);
  const params = new URLSearchParams({ paginated: "true", product_id: productId, product_collection: collection, file_kind: "files", limit: String(pageSize), offset: String(page * pageSize), q: query });
  const state = useResource<DocPage>(`/managers/${managerId}/documents?${params}`, revision);
  const total = state.data?.total;
  return <section className="panel product-documents">
    <div className="panel-head"><div><h2>相关资料{total !== undefined && <small> {total} 份</small>}</h2><p>{collection === "investor_shares" ? "当前产品的投资者份额表、持仓表和确认单。" : collection === "common" ? "合同、备案和账户资料，每份资料展示最新版本；核验状态以文件标注为准。" : "当前产品的关联资料，净值、估值类资料不在此展示。"}</p></div>{canWrite && <Button variant="outline" onClick={() => { setCollection("all"); setSearch(""); setQuery(""); setPage(0); onUpload(); }}><Upload size={15} />上传资料</Button>}</div>
    <div className="product-document-controls">
      <div className="product-document-collections" aria-label="产品资料分类">{collections.filter(([id]) => id !== "investor_shares" || canReadInvestors).map(([id, label]) => <button type="button" key={id} aria-pressed={collection === id} onClick={() => { setCollection(id); setPage(0); }}>{label}</button>)}</div>
      <Input aria-label="搜索本产品资料" placeholder="搜索本产品资料" type="search" value={search} onChange={event => setSearch(event.target.value)} />
    </div>
    <ErrorNote error={state.error} />
    <div aria-busy={state.loading}>
      {state.data?.items.length ? state.data.items.map(document => <div className="product-document-row" key={document.id}>
        <FileText size={22} className="product-document-icon" aria-hidden="true" />
        <div className="product-document-name"><strong>{document.canonical_name || document.title || document.filename}</strong><small>{collection === "investor_shares" ? "投资者份额" : materialCategoryLabel(materialCategoryOf(document))} · {materialVerificationLabel(document.verification_status)}{document.version_no ? ` · V${document.version_no}` : ""} · {document.business_date || timestamp(document.received_at)} · {document.uploader_name || sourceLabel(document.source)}</small>{document.title && document.title !== document.filename && <small>{document.filename}</small>}</div>
        <Button variant="outline" onClick={() => setSelected(document)} aria-label={`查看 ${document.canonical_name || document.title || document.filename}`}>查看</Button>
      </div>) : <Empty title={state.loading ? "正在读取产品资料…" : state.error ? "产品资料暂不可用" : query ? "没有匹配的资料" : collection === "common" ? "暂无常用资料" : "暂无此类资料"} text={query ? "试试其他关键词；净值、估值类资料请在对应业务页查看。" : collection === "investor_shares" ? "关联当前产品的份额表、持仓表和确认单会显示在这里。" : "可在“全部”中核对资料归属和分类；净值、估值类资料请在对应业务页查看。"}>
        {collection !== "all" && <Button variant="outline" onClick={() => { setCollection("all"); setPage(0); }}>查看全部资料</Button>}
      </Empty>}
    </div>
    {(page > 0 || (total ?? 0) > pageSize) && <div className="daily-task-footer"><span>第 {page + 1} 页{total !== undefined ? ` · 共 ${total} 份` : ""}</span><div className="row-actions"><Button variant="ghost" disabled={page === 0 || state.loading} onClick={() => setPage(value => value - 1)}>上一页</Button><Button variant="ghost" disabled={state.loading || total === undefined || (page + 1) * pageSize >= total} onClick={() => setPage(value => value + 1)}>下一页</Button></div></div>}
    <Dialog open={Boolean(selected)} onOpenChange={open => { if (!open) setSelected(null); }}>
      <DialogContent className="product-document-dialog"><DialogHeader><DialogTitle>{selected?.canonical_name || selected?.title || selected?.filename || "产品资料"}</DialogTitle><DialogDescription>当前产品的资料 · 关闭后返回原列表</DialogDescription></DialogHeader>
        {selected && <DocumentDetail key={selected.id} document={selected} canDownload={canDownload} canReview={canWrite && (selected.sensitivity !== "investor_sensitive" || canManageInvestors)} revision={revision} onReview={document => { setSelected(null); onReview(document); }} />}
      </DialogContent>
    </Dialog>
  </section>;
}
