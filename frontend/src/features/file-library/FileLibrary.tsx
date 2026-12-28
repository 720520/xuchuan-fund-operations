import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Menu } from "@base-ui/react/menu";
import {
  Archive, Building2, ChevronRight, Download, Ellipsis, FileText, Folder, FolderInput,
  FolderOpen, FolderPlus, Pencil, Search, Trash2, Upload, X,
} from "lucide-react";
import { api, downloadFile, timestamp, useResource, type Product } from "../../api";
import { Button } from "../../components/ui/button";
import { Input } from "../../components/ui/input";
import { ErrorNote } from "../../components/workspace-primitives";
import { CommonInfo } from "./CommonInfo";
import { LibraryDialog, type Action } from "./LibraryDialog";
import { folderMap, folderPath, visibleEntries, type Entry } from "./tree";
import "./library.css";

type Props = {
  managerId: string;
  product?: Product;
  products: Product[];
  revision: number;
  canWrite: boolean;
  canDownload: boolean;
};

function EntryMenu({ item, onAction, disabled }: { item: Entry; onAction: (action: Action) => void; disabled: boolean }) {
  return <Menu.Root>
    <Menu.Trigger className="library-icon" aria-label={"更多操作 " + item.name} disabled={disabled}><Ellipsis size={17} /></Menu.Trigger>
    <Menu.Portal>
      <Menu.Positioner align="end" sideOffset={4} className="z-50">
        <Menu.Popup className="library-menu">
          <Menu.Item onClick={() => onAction({ kind: "rename", item })}><Pencil />重命名</Menu.Item>
          <Menu.Item onClick={() => onAction({ kind: "move", item })}><FolderInput />移动到</Menu.Item>
          <Menu.Item onClick={() => onAction({ kind: "remove", item })}><Trash2 />移出</Menu.Item>
        </Menu.Popup>
      </Menu.Positioner>
    </Menu.Portal>
  </Menu.Root>;
}

function Locations({ products, selected, onSelect, disabled }: {
  products: Product[]; selected: string; onSelect: (id: string) => void; disabled: boolean;
}) {
  const [term, setTerm] = useState("");
  const filtered = products.filter(p => (p.name + " " + p.code).toLowerCase().includes(term.trim().toLowerCase()));
  return <>
    <nav aria-label="资料夹位置" className="library-nav">
      <button disabled={disabled} aria-pressed={!selected} onClick={() => onSelect("")}><Building2 />公司资料</button>
      <h3>产品资料</h3>
      {products.length > 8 && <Input type="search" aria-label="搜索产品" placeholder="搜索产品" value={term} onChange={e => setTerm(e.target.value)} />}
      <div>
        {filtered.map(p => <button key={p.id} disabled={disabled} aria-pressed={selected === p.id}
          title={p.name + " · " + p.code} onClick={() => onSelect(p.id)}>
          {selected === p.id ? <FolderOpen /> : <Folder />}<span>{p.name}</span>
        </button>)}
        {!filtered.length && <small>{term ? "没有匹配的产品" : "暂无产品"}</small>}
      </div>
    </nav>
    <select aria-label="选择资料夹" className="library-switch" value={selected} disabled={disabled} onChange={e => onSelect(e.target.value)}>
      <option value="">公司资料</option>
      <optgroup label="产品资料">{products.map(p => <option key={p.id} value={p.id}>{p.name} · {p.code}</option>)}</optgroup>
    </select>
  </>;
}

export default function FileLibrary(props: Props) {
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false);
  const productId = props.product?.id || selected;
  return <div className="file-library">
    <div className={props.product ? "panel" : "panel library-layout"}>
      {!props.product && <Locations products={props.products} selected={selected} onSelect={setSelected} disabled={busy} />}
      <Contents key={productId} {...props} productId={productId} busy={busy} setBusy={setBusy} />
    </div>
  </div>;
}

function Contents({ managerId, productId, products, canWrite, canDownload, revision, busy, setBusy }: Props & {
  productId: string; busy: boolean; setBusy: (value: boolean) => void;
}) {
  const base = "/managers/" + managerId;
  const path = base + "/library";
  const input = useRef<HTMLInputElement>(null);
  const [version, setVersion] = useState(0);
  const [parentId, setParentId] = useState<string | null>(null);
  const [action, setAction] = useState<Action | null>(null);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState<{ text: string; duplicates?: string[] } | null>(null);
  const [progress, setProgress] = useState("");
  const [dragging, setDragging] = useState(false);
  const [checked, setChecked] = useState<string[]>([]);
  const state = useResource<Entry[]>(path + (productId ? "?product_id=" + productId : ""), revision + version);
  const entries = state.data || [];
  const folders = folderMap(entries);
  const missing = !!parentId && !folders.has(parentId) && !!state.data;
  const trail = folderPath(folders, parentId);
  const items = visibleEntries(entries, folders, parentId, query);
  const files = items.filter(item => item.document_id);
  const selected = files.filter(item => checked.includes(item.id));
  const tooLarge = selected.length > 100 || selected.reduce((bytes, item) => bytes + (item.size || 0), 0) > 250 * 1024 * 1024;
  const title = productId ? products.find(p => p.id === productId)?.name || "产品资料" : "公司资料";
  const disabled = busy || !state.data || missing;

  // Give people time to review the full list of skipped files.
  useEffect(() => {
    if (!notice || notice.duplicates?.length) return;
    const timer = window.setTimeout(() => setNotice(null), 4000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  function open(id: string | null) {
    setParentId(id); setQuery(""); setChecked([]); setError(""); setNotice(null);
  }

  function saved(text: string, duplicates?: string[]) {
    setAction(null);
    setVersion(previous => previous + 1);
    setNotice({ text, duplicates });
    setError("");
    setChecked([]);
  }

  async function upload(files: File[]) {
    if (disabled || !canWrite || !files.length) return;
    setBusy(true);
    setError("");
    setNotice(null);
    const params = new URLSearchParams();
    if (productId) params.set("product_id", productId);
    if (parentId) params.set("parent_id", parentId);
    const errors: string[] = [];
    const duplicates: string[] = [];
    let added = 0;
    for (const [index, file] of files.entries()) {
      setProgress(`正在上传 ${index + 1} / ${files.length} · ${file.name}`);
      try {
        const body = new FormData();
        body.set("file", file);
        const result = await api<{ added: number }>(path + "/upload?" + params, { method: "POST", body });
        added += result.added;
        if (result.added === 0) duplicates.push(file.name);
      } catch (caught) {
        errors.push(file.name + "：" + (caught as Error).message);
      }
    }
    if (added) setQuery("");
    setProgress("");
    saved([
      added ? `已保存 ${added} 个文件` : "",
      duplicates.length ? `${duplicates.length} 个文件已在这里` : "",
      errors.length ? `${errors.length} 个文件上传失败` : "",
    ].filter(Boolean).join("，"), files.length > 1 ? duplicates : undefined);
    setError(errors.join("；"));
    setBusy(false);
  }

  async function download() {
    setBusy(true); setError(""); setNotice(null);
    try {
      await downloadFile(path + "/download", "资料夹.zip", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ entry_ids: selected.map(item => item.id) }),
      });
      setChecked([]);
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <section className={"library-body" + (dragging ? " is-dragging" : "")}
    onDragOver={event => {
      event.preventDefault();
      if (canWrite && !disabled && event.dataTransfer.types.includes("Files")) setDragging(true);
    }}
    onDragLeave={event => { if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) setDragging(false); }}
    onDrop={event => { event.preventDefault(); setDragging(false); void upload([...event.dataTransfer.files]); }}>
    <header>
      <div className="library-crumbs">
        <button disabled={busy || (!parentId && !query)} onClick={() => open(null)}>{title}</button>
        {trail.map(folder => <span key={folder.id}>
          <ChevronRight size={16} /><button disabled={busy || (folder.id === parentId && !query)} onClick={() => open(folder.id)}>{folder.name}</button>
        </span>)}
      </div>
      {canWrite && <div className="row-actions">
        <Button variant="ghost" disabled={disabled} onClick={() => setAction({ kind: "link" })}><Archive />从档案添加</Button>
        <Button variant="outline" disabled={disabled} onClick={() => setAction({ kind: "folders" })}><FolderPlus />新建文件夹</Button>
        <Button disabled={disabled} onClick={() => input.current?.click()}><Upload />上传文件</Button>
        <input type="file" multiple hidden ref={input} aria-label="选择上传文件"
          onChange={event => { void upload(Array.from(event.target.files || [])); event.target.value = ""; }} />
      </div>}
    </header>
    {!parentId && <CommonInfo path={path} productId={productId} title={title}
      canWrite={canWrite} disabled={busy} revision={revision}
      onNotice={text => setNotice(text ? { text } : null)} />}
    <div className="library-tools">
      <label><Search size={16} /><Input type="search" aria-label="搜索文件名" placeholder="搜索文件名" value={query}
        onChange={event => { setQuery(event.target.value); setChecked([]); }} /></label>
      {selected.length > 0 && canDownload
        ? <Button variant="outline" disabled={busy || tooLarge} onClick={download}><Download />打包下载（{selected.length}）</Button>
        : <small role="status">{progress || (state.loading ? "正在读取…" : items.length ? `共 ${items.length} 项` : "")}</small>}
    </div>
    <ErrorNote error={tooLarge ? "请分批下载，每次最多 100 个文件、合计 250 MiB。" : error || state.error} />
    {missing ? <p className="library-empty">当前文件夹已移出或移动<Button variant="outline" onClick={() => open(null)}>返回根目录</Button></p>
    : !items.length && state.data ? <div className="library-empty">
      {query.trim() ? <><Search /><strong>没有找到匹配的文件</strong><Button variant="ghost" onClick={() => setQuery("")}>清除搜索</Button></>
        : <><FolderOpen /><strong>这里还没有文件</strong>{canWrite && <p>拖入文件，或点击「上传文件」</p>}</>}
    </div> : !!items.length && <div className="library-list" aria-label="文件列表">
      <div className="library-line library-columns">
        <span>{canDownload && !!files.length && <input type="checkbox" aria-label="全选文件" checked={selected.length === files.length}
          ref={node => { if (node) node.indeterminate = selected.length > 0 && selected.length < files.length; }}
          onChange={event => setChecked(event.target.checked ? files.map(item => item.id) : [])} />}</span>
        <span>名称</span><span className="library-time">添加时间</span><span className="library-actions">操作</span>
      </div>
      {items.map(item => {
        const file = !!item.document_id;
        const location = query.trim() && item.parent_id !== parentId ? folderPath(folders, item.parent_id).map(folder => folder.name).join(" / ") : "";
        return <div key={item.id} className="library-line">
          <span>{file && canDownload && <input type="checkbox" aria-label={"选择 " + item.name} checked={checked.includes(item.id)}
            onChange={event => setChecked(event.target.checked ? [...checked, item.id] : checked.filter(id => id !== item.id))} />}</span>
          <div className="library-name">
            {file ? <FileText /> : <Folder />}
            <div><button type="button" disabled={busy || (file && !canDownload)} title={item.filename || item.name}
              onClick={() => file ? setAction({ kind: "preview", item }) : open(item.id)}>{item.name}</button>
              {location && <small>{location}</small>}
            </div>
          </div>
          <time className="library-time" dateTime={item.created_at}>{timestamp(item.created_at)}</time>
          <div className="library-actions">
            {file && canDownload && <a className="library-icon" aria-label={"下载 " + item.name} title="下载原件"
              href={`/api/documents/${item.document_id}/download`}><Download size={16} /></a>}
            {canWrite && <EntryMenu item={item} onAction={setAction} disabled={disabled} />}
          </div>
        </div>;
      })}
    </div>}
    {dragging && <div className="library-drop"><Upload />松开即可上传到「{trail.at(-1)?.name || title}」</div>}
    {notice && !action && createPortal(
      <div className="toast library-toast" role="status" aria-atomic="true" key={version}>
        <div>
          <span>{notice.text}</span>
          {!!notice.duplicates?.length && <div className="library-duplicates">
            <strong>已跳过的重复文件</strong>
            <ul aria-label="重复文件名" tabIndex={0}>
              {notice.duplicates.map((name, index) => <li key={index}>{name}</li>)}
            </ul>
          </div>}
        </div>
        <button type="button" aria-label="关闭提示" onClick={() => setNotice(null)}><X size={16} /></button>
      </div>, document.body,
    )}
    {action && <LibraryDialog action={action} base={base} products={products} revision={revision + version}
      productId={productId} parentId={parentId} entries={entries} onClose={() => setAction(null)}
      onSaved={text => { if (["link", "folders"].includes(action.kind)) setQuery(""); saved(text); }} />}
  </section>;
}
