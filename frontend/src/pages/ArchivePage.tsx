import { useState } from "react";
import { ChevronDown, ChevronRight, FileArchive, FileText, Search, SlidersHorizontal, Upload } from "lucide-react";
import { sourceLabel, timestamp, useResource, type Doc, type Investor, type Product } from "../api";
import { useDebouncedValue, type RecordPage } from "../query-resource";
import { DocumentDetail } from "../components/product-documents";
import { Button } from "../components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "../components/ui/dialog";
import { Input } from "../components/ui/input";
import { Empty, ErrorNote, PageTitle } from "../components/workspace-primitives";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table";
import { LibraryDialog } from "../features/file-library/LibraryDialog";
import "./archive.css";

type FileRow = Doc & { folded_count?: number };
type Page = RecordPage<FileRow>;
type Actions = {
  products: Product[];
  canDownload: boolean;
  canWrite: boolean;
  view: (doc: Doc) => void;
  add: (doc: Doc) => void;
};
type Props = {
  managerId: string; revision: number; products: Product[]; investors: Investor[];
  productId: string; onProduct: (id: string) => void;
  investorId: string; onInvestor: (id: string) => void;
  canWrite: boolean; canManageInvestors: boolean; canReadInvestors: boolean; canDownload: boolean;
  onUpload: (productId?: string) => void; onReview: (doc: Doc) => void; onNotice: (message: string) => void;
};
const pageSize = 50;
const memberPageSize = 20;
const sources = ["email", "upload", "library", "bulk_upload", "business_material", "lifecycle_material", "material_version", "directory_import"];

function ownership(doc: Doc, products: Product[]) {
  const names = doc.products?.map(product => product.name) || [];
  if (!names.length && doc.product_id) {
    const product = products.find(p => p.id === doc.product_id);
    if (product) names.push(product.name);
  }
  return [...names, ...(doc.investors || []).map(investor => investor.display_name)].join("、");
}

function Pagination({ page, data, loading, onPage }: {
  page: number; data?: Page; loading: boolean; onPage: (page: number) => void;
}) {
  if (!page && (!data || data.total <= data.limit)) return null;
  return <div className="daily-task-footer">
    <span>第 {page + 1} 页{data && ` / 共 ${Math.ceil(data.total / data.limit)} 页`}</span>
    <div className="row-actions">
      <Button variant="ghost" disabled={!page || loading} onClick={() => onPage(page - 1)}>上一页</Button>
      <Button variant="ghost" disabled={loading || !data || data.offset + data.limit >= data.total} onClick={() => onPage(page + 1)}>下一页</Button>
    </div>
  </div>;
}

function PackageContents({ id, path, revision, actions }: { id: string; path: string; revision: number; actions: Actions }) {
  const [page, setPage] = useState(0);
  const params = new URLSearchParams({ paginated: "true", file_kind: "grouped", archive_id: id, limit: String(memberPageSize), offset: String(page * memberPageSize) });
  const state = useResource<Page>(path + "?" + params, revision);
  return <>
    {state.data?.items.map(doc => <ArchiveRow key={doc.id} doc={doc} actions={actions} path={path} revision={revision} member />)}
    {(!state.data?.items.length || state.error || state.data.total > state.data.limit || page > 0) &&
      <TableRow className="archive-member"><TableCell colSpan={5}>
        <ErrorNote error={state.error} />
        {!state.data?.items.length && !state.error && <span role="status">{state.loading ? "正在读取包内文件…" : "没有可展开的文件，请刷新列表。"}</span>}
        <Pagination page={page} data={state.data} loading={state.loading} onPage={setPage} />
      </TableCell></TableRow>}
  </>;
}

function ArchiveRow({ doc, actions, path, revision, member }: {
  doc: FileRow; actions: Actions; path: string; revision: number; member?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const group = Boolean(doc.folded_count);
  const owner = ownership(doc, actions.products);
  const source = doc.source === "email" ? "邮件附件" : sourceLabel(doc.source);
  const time = timestamp(doc.received_at);
  const activate = group ? () => setOpen(!open) : () => actions.view(doc);
  return <>
    <TableRow className={member ? "archive-member" : undefined}>
      <TableCell>
        <div className="archive-name">
          {group ? <FileArchive size={18} /> : <FileText size={18} />}
          <div>
            <button className="archive-filename" title={doc.filename} onClick={activate}
              aria-expanded={group ? open : undefined}>{doc.filename}</button>
            {group && <small>折叠了 {doc.folded_count} 份数据文件</small>}
            <small className="archive-mobile-meta">{[owner, source, time].filter(Boolean).join(" · ")}</small>
          </div>
        </div>
      </TableCell>
      <TableCell><span className="archive-owner" title={owner}>{owner || "—"}</span></TableCell>
      <TableCell title={doc.uploader_name || undefined}>{source}</TableCell>
      <TableCell><time dateTime={doc.received_at}>{time}</time></TableCell>
      <TableCell><div className="archive-actions">
        <button onClick={activate} aria-expanded={group ? open : undefined}>
          {group ? <>{open ? <ChevronDown /> : <ChevronRight />}{open ? "收起" : "展开"}</> : actions.canDownload ? "预览" : "详情"}
        </button>
        {actions.canDownload && <a href={`/api/documents/${doc.id}/download`}>下载</a>}
        {actions.canWrite && <button onClick={() => actions.add(doc)}>添加至资料夹</button>}
      </div></TableCell>
    </TableRow>
    {group && open && <PackageContents id={doc.id} path={path} revision={revision} actions={actions} />}
  </>;
}

export function ArchivePage({ managerId, revision, products, investors, productId, onProduct, investorId, onInvestor,
  canWrite, canManageInvestors, canReadInvestors, canDownload, onUpload, onReview, onNotice }: Props) {
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const [source, setSource] = useState("");
  const [more, setMore] = useState(Boolean(investorId));
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [selected, setSelected] = useState<Doc | null>(null);
  const [adding, setAdding] = useState<Doc | null>(null);
  const term = useDebouncedValue(search.trim());
  const base = `/managers/${managerId}`;
  const path = base + "/documents";
  const params = new URLSearchParams({ paginated: "true", file_kind: "grouped", limit: String(pageSize), offset: String(page * pageSize) });
  if (term) params.set("q", term);
  if (source) params.set("source", source);
  if (productId) params.set("product_id", productId);
  if (investorId) params.set("investor_id", investorId);
  if (from) params.set("saved_from", from);
  if (to) params.set("saved_to", to);
  const invalid = Boolean(from && to && from > to);
  const pending = term !== search.trim();
  const state = useResource<Page>(pending || invalid ? null : path + "?" + params, revision);
  const filtered = search || source || productId || investorId || from || to;
  const actions = { products, canWrite, canDownload, view: setSelected, add: setAdding };
  const associated = adding?.products?.length ? adding.products.map(p => p.id) : [adding?.product_id];
  const targetId = productId || (associated.length === 1 ? associated[0] : "");
  const extraCount = [investorId, from || to].filter(Boolean).length;

  function reset() {
    setPage(0); setSearch(""); setSource(""); onProduct(""); onInvestor(""); setFrom(""); setTo("");
  }

  return <>
    <PageTitle eyebrow="ARCHIVE" title="文件档案" text="邮件中的批量数据按压缩包折叠，搜索可直接找到包内文件。">
      {canWrite && <Button onClick={() => onUpload(productId || undefined)}><Upload />上传文件</Button>}
    </PageTitle>
    <section className="panel simple-archive">
      <div className="archive-filters">
        <label className="archive-search"><Search size={16} />
          <Input type="search" aria-label="搜索文件" placeholder="搜索文件名或关联对象" value={search}
            onChange={e => { setSearch(e.target.value); setPage(0); }} />
        </label>
        <select aria-label="按产品查看文件" value={productId} onChange={e => { onProduct(e.target.value); setPage(0); }}>
          <option value="">全部产品</option>
          {products.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
        <select aria-label="按来源查看文件" value={source} onChange={e => { setSource(e.target.value); setPage(0); }}>
          <option value="">全部来源</option>
          {sources.map(value => <option key={value} value={value}>{value === "email" ? "邮件附件" : sourceLabel(value)}</option>)}
        </select>
        <Button variant="ghost" aria-expanded={more} onClick={() => setMore(!more)}>
          <SlidersHorizontal />更多筛选{extraCount > 0 && `（${extraCount}）`}
        </Button>
        {filtered && <Button variant="ghost" onClick={reset}>清空</Button>}
        <small role="status">{state.data && `共 ${state.data.total.toLocaleString("zh-CN")} 项`}</small>
        {more && <div className="archive-extra">
          {investors.length > 0 && <select aria-label="按投资者查看文件" value={investorId} onChange={e => { onInvestor(e.target.value); setPage(0); }}>
            <option value="">全部投资者</option>
            {investors.map(i => <option key={i.id} value={i.id}>{i.display_name}</option>)}
          </select>}
          <span>保存日期</span>
          <Input type="date" aria-label="开始日期" value={from} max={to || undefined} onChange={e => { setFrom(e.target.value); setPage(0); }} />
          <span>至</span>
          <Input type="date" aria-label="结束日期" value={to} min={from || undefined} onChange={e => { setTo(e.target.value); setPage(0); }} />
        </div>}
      </div>
      <ErrorNote error={invalid ? "开始日期不能晚于结束日期" : state.error} />
      {state.data?.items.length ? <Table>
        <TableHeader><TableRow>{["文件名称", "关联对象", "来源", "保存时间", "操作"].map(label =>
          <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
        <TableBody key={params.toString()}>{state.data.items.map(doc =>
          <ArchiveRow key={doc.id} doc={doc} actions={actions} path={path} revision={revision} />)}
        </TableBody>
      </Table> : !invalid && <Empty title={pending || state.loading ? "正在读取文件…" : state.error ? "文件列表暂不可用" : filtered ? "没有匹配的文件" : "暂无文件资料"}
        text={pending || state.loading || state.error ? "" : filtered ? "换个关键词或清空筛选后重试。" : "上传文件后即可在这里查找。"} />}
      <Pagination page={page} data={state.data} loading={state.loading} onPage={setPage} />
    </section>
    {selected && <Dialog open onOpenChange={open => { if (!open) setSelected(null); }}>
      <DialogContent className="product-document-dialog">
        <DialogHeader>
          <DialogTitle>{selected.canonical_name || selected.title || selected.filename}</DialogTitle>
          <DialogDescription>{ownership(selected, products) || "文件档案"} · {(selected.size / 1024).toFixed(1)} KB</DialogDescription>
        </DialogHeader>
        <DocumentDetail document={selected} canDownload={canDownload} canDownloadPackage={canReadInvestors}
          canReview={canWrite && (selected.sensitivity !== "investor_sensitive" || canManageInvestors)}
          revision={revision} onReview={doc => { setSelected(null); onReview(doc); }} />
      </DialogContent>
    </Dialog>}
    {adding && <LibraryDialog action={{ kind: "add", document: adding }} base={base} products={products}
      productId={products.find(p => p.id === targetId)?.id || ""} revision={revision} onClose={() => setAdding(null)}
      onSaved={message => { setAdding(null); onNotice(message); }} />}
  </>;
}
