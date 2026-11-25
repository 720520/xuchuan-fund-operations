import { useState } from "react";
import { Upload } from "lucide-react";
import { timestamp, sourceLabel, useResource, type Doc, type DocPage, type Product, type Investor } from "../api";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Empty, ErrorNote, PageTitle } from "../components/workspace-primitives";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table";

function ArchiveScope({ names, label, compact }: { names: string[]; label: string; compact: boolean }) {
  if (!names.length) return <>—</>;
  if (!compact || names.length === 1) return <>{names.join("、")}</>;
  return <details className="archive-scope"><summary>{names.length} 个{label}</summary><ul>{names.map(name => <li key={name}>{name}</li>)}</ul></details>;
}

export function ArchivePage({ managerId, revision, products, investors, productId, onProduct, investorId, onInvestor, canWrite, canManageInvestors, canDownload, onUpload, onPreview, onReview }: {
  managerId: string; revision: number; products: Product[]; productId: string; onProduct: (id: string) => void;
  investors: Investor[]; canManageInvestors: boolean; onReview: (document: Doc) => void;
  investorId: string; onInvestor: (id: string) => void;
  canWrite: boolean; canDownload: boolean; onUpload: (productId?: string) => void; onPreview: (document: Doc) => void;
}) {
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const [organization, setOrganization] = useState("all");
  const fileKind = "files";
  const compressed = false;
  const params = new URLSearchParams({ paginated: "true", limit: "50", offset: String(page * 50), q: search, status: organization, file_kind: fileKind });
  if (productId) params.set("product_id", productId);
  if (investorId) params.set("investor_id", investorId);
  const state = useResource<DocPage>(`/managers/${managerId}/documents?${params}`, revision);
  return <>
      <PageTitle eyebrow="FILES, SIMPLY SAVED" title="档案" text="压缩包由后台自动展开，直接查找和使用文件；解压异常在待办中处理。">
      {canWrite && <Button onClick={() => onUpload(productId || undefined)}><Upload />上传文件</Button>}
    </PageTitle>
    <section className="panel simple-archive">
      <div className="list-tools"><Input aria-label="搜索文件" placeholder="搜索文件名" value={search} onChange={event => { setSearch(event.target.value); setPage(0); }} />
        <select aria-label="按产品查看文件" value={productId} onChange={event => { onProduct(event.target.value); setPage(0); }}><option value="">全部产品</option>{products.map(product => <option key={product.id} value={product.id}>{product.name}</option>)}</select>
        {investors.length > 0 && <select aria-label="按投资者查看文件" value={investorId} onChange={event => { onInvestor(event.target.value); setPage(0); }}><option value="">全部投资者</option>{investors.map(investor => <option key={investor.id} value={investor.id}>{investor.display_name}</option>)}</select>}
        <select aria-label="按整理状态查看文件" value={organization} onChange={event => { setOrganization(event.target.value); setPage(0); }}><option value="all">全部资料</option><option value="pending">待整理</option></select>
        <span className="muted">{state.data?.total ?? 0} 个文件</span>
      </div>
      <ErrorNote error={state.error} />
      {state.data?.items.length ? <Table><TableHeader><TableRow>{["文件名", "所属产品", "所属投资者", "核验状态", "保存时间", "上传人 / 来源", "操作"].map(label => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader><TableBody>{state.data.items.map(doc => {
        const productNames = doc.products?.map(product => product.name) || [];
        if (!productNames.length && doc.product_id) {
          const product = products.find(value => value.id === doc.product_id);
          if (product) productNames.push(product.name);
        }
        const investorNames = doc.investors?.map(investor => investor.display_name) || [];
        return <TableRow key={doc.id}>
        <TableCell><strong className={`archive-filename${compressed ? " archive-filename-clamped" : ""}`} title={doc.filename}>{doc.filename}</strong><small className="block-sub">{(doc.size / 1024).toFixed(1)} KB</small><div className="archive-mobile-ownership">产品：<ArchiveScope names={productNames} label="产品" compact={compressed} /><br />投资者：<ArchiveScope names={investorNames} label="投资者" compact={compressed} /></div></TableCell>
        <TableCell><ArchiveScope names={productNames} label="产品" compact={compressed} /></TableCell>
        <TableCell><ArchiveScope names={investorNames} label="投资者" compact={compressed} /></TableCell>
        <TableCell>{doc.material_status === "pending" && <small className="block-sub">待整理</small>}{({ valid: "有效", expired: "过期", disabled: "停用", pending_verification: "待核验" })[doc.verification_status || "pending_verification"]}</TableCell>
        <TableCell>{timestamp(doc.received_at)}</TableCell><TableCell>{doc.uploader_name || sourceLabel(doc.source)}{doc.metadata_json?.archive_document_id && <details className="archive-scope"><summary>解压来源</summary><p>{doc.metadata_json.archive_member_path}</p>{canDownload && canManageInvestors && <a className="text-link" href={`/api/documents/${doc.metadata_json.archive_document_id}/download`}>下载原压缩包</a>}</details>}</TableCell>
        <TableCell><div className="row-actions">{canWrite && (doc.sensitivity !== "investor_sensitive" || canManageInvestors) && <Button variant="ghost" onClick={() => onReview(doc)}>归属 / 核验</Button>}{canDownload ? <><Button variant="ghost" onClick={() => onPreview(doc)}>预览</Button><a className="text-link" href={`/api/documents/${doc.id}/download`}>下载</a></> : <span className="muted">无原件查看权限</span>}</div></TableCell>
      </TableRow>; })}</TableBody></Table> : <Empty title={state.loading ? "正在读取文件…" : state.error ? "文件列表暂不可用" : compressed ? "暂无压缩包" : "暂无文件资料"} text={search || productId || investorId ? "可以更换搜索词、产品或投资者筛选。" : compressed ? "邮件和上传文件中的压缩包会单独保存在这里。" : "上传文件后即可在这里查找。"} />}
      <div className="daily-task-footer"><span>第 {page + 1} 页</span><div className="row-actions"><Button variant="ghost" disabled={page === 0 || state.loading} onClick={() => setPage(page - 1)}>上一页</Button><Button variant="ghost" disabled={state.loading || !state.data || (page + 1) * 50 >= state.data.total} onClick={() => setPage(page + 1)}>下一页</Button></div></div>
    </section>
  </>;
}
