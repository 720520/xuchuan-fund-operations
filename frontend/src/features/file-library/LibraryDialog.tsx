import { useState } from "react";
import { Download } from "lucide-react";
import { post, timestamp, useResource, type Doc, type DocPage, type Product } from "../../api";
import { useDebouncedValue } from "../../query-resource";
import { DocumentPreview } from "../../components/document-preview";
import { ErrorNote } from "../../components/workspace-primitives";
import { Button } from "../../components/ui/button";
import { Dialog, DialogContent, DialogTitle, DialogDescription, DialogHeader } from "../../components/ui/dialog";
import { Input } from "../../components/ui/input";
import { moveTargets, type Entry } from "./tree";
import "./library.css";

export type Action = { kind: "folders" | "link" } | {
  kind: "rename" | "move" | "remove" | "preview";
  item: Entry;
};

type Props = {
  action: Action | { kind: "add"; document: Doc };
  base: string;
  revision: number;
  products: Product[];
  productId: string;
  parentId?: string | null;
  entries?: Entry[];
  onClose: () => void;
  onSaved: (message: string) => void;
};

const labels = { add: "添加至资料夹", folders: "新建文件夹", link: "从档案添加", rename: "重命名", move: "移动到", remove: "确认移出" };

function ArchivePicker({ path, revision, existing, selected, onSelect }: {
  path: string; revision: number; existing: Set<string | null>; selected: string[]; onSelect: (ids: string[]) => void;
}) {
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const term = useDebouncedValue(search.trim());
  const params = new URLSearchParams({ paginated: "true", q: term, limit: "25", offset: String(page * 25) });
  const state = useResource<DocPage>(term === search.trim() ? path + "?" + params : null, revision);
  const total = state.data?.total;
  return <>
    <Input type="search" aria-label="搜索档案文件" placeholder="搜索档案文件名" value={search}
      onChange={event => { setSearch(event.target.value); setPage(0); }} />
    <ErrorNote error={state.error} />
    {selected.length === 100 && <p role="status">每次最多添加 100 个文件</p>}
    <div className="library-options">
      {(term !== search.trim() || state.loading) && <p role="status">正在读取档案…</p>}
      {total === 0 && <p>没有找到文件</p>}
      {state.data?.items.map(doc => {
        const added = existing.has(doc.id);
        return <label key={doc.id}>
          <input type="checkbox" checked={added || selected.includes(doc.id)}
            disabled={added || (selected.length >= 100 && !selected.includes(doc.id))}
            onChange={event => onSelect(event.target.checked ? [...selected, doc.id] : selected.filter(id => id !== doc.id))} />
          <span>{doc.filename}<small>{timestamp(doc.received_at)}{doc.products?.length ? " · " + doc.products.map(p => p.name).join("、") : ""}</small></span>
          {added && <small>已添加</small>}
        </label>;
      })}
    </div>
    {(page > 0 || (total || 0) > 25) && <div className="row-actions">
      <Button type="button" variant="ghost" disabled={!page || state.loading} onClick={() => setPage(page - 1)}>上一页</Button>
      <span>第 {page + 1} 页</span>
      <Button type="button" variant="ghost" disabled={state.loading || (page + 1) * 25 >= (total || 0)} onClick={() => setPage(page + 1)}>下一页</Button>
    </div>}
  </>;
}

export function LibraryDialog({ action, base, products, productId, parentId = null, entries = [], revision, onClose, onSaved }: Props) {
  const { kind } = action;
  const item = "item" in action ? action.item : null;
  const [name, setName] = useState(item?.name || "");
  const [targetProduct, setTargetProduct] = useState(productId);
  const [targetFolder, setTargetFolder] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const loadTarget = kind === "add" || (kind === "move" && targetProduct !== productId);
  const target = useResource<Entry[]>(loadTarget
    ? base + "/library" + (targetProduct ? "?product_id=" + targetProduct : "") : null, revision);

  if (kind === "preview") {
    const { name, document_id, filename } = action.item;
    return <Dialog open onOpenChange={open => { if (!open) onClose(); }}>
      <DialogContent className="live-dialog document-preview-dialog library-preview">
        <DialogHeader><DialogTitle>{name}</DialogTitle><DialogDescription>文件预览</DialogDescription></DialogHeader>
        <div className="document-preview">
          <div className="document-preview-head"><strong>{filename}</strong>
            <a className="text-link" href={`/api/documents/${document_id}/download`}><Download size={15} />下载原件</a>
          </div>
          <DocumentPreview document={{ id: document_id!, filename: filename! }} title={"预览 " + name} />
        </div>
      </DialogContent>
    </Dialog>;
  }
  const destination = loadTarget ? target.data || [] : entries;
  const folders = kind === "move" || kind === "add" ? moveTargets(destination, item || undefined) : [];
  const alreadyAdded = kind === "add" && destination.some(entry =>
    entry.parent_id === (targetFolder || null) && entry.document_id === action.document.id);
  const nonempty = kind === "remove" && entries.some(entry => entry.parent_id === action.item.id);
  const submitDisabled = busy || nonempty || alreadyAdded || (loadTarget && (!target.data || target.loading || !!target.error)) ||
    (kind === "move" && targetProduct === productId && targetFolder === (item?.parent_id || "")) ||
    (kind === "link" && !chosen.length) || (["folders", "rename"].includes(kind) && !name.trim());

  async function save() {
    if (submitDisabled) return;
    setBusy(true);
    setError("");
    const endpoint = base + "/library";
    const location = { product_id: productId || null, parent_id: parentId };
    try {
      if (kind === "link" || kind === "add") {
        const payload = kind === "add"
          ? { product_id: targetProduct || null, parent_id: targetFolder || null, document_ids: [action.document.id] }
          : { ...location, document_ids: chosen };
        const { added } = await post<{ added: number }>(endpoint + "/link", payload);
        if (kind === "add") {
          const title = products.find(p => p.id === targetProduct)?.name || "公司资料";
          const folder = folders.find(entry => entry.id === targetFolder);
          onSaved(added ? `已添加至「${title}${folder ? " / " + folder.name : ""}」` : "文件已在这里");
          return;
        }
        onSaved(added ? `已添加 ${added} 个文件` : "文件已在这里");
      } else if (kind === "folders") {
        await post(endpoint + "/folders", { ...location, name });
        onSaved("已新建文件夹");
      } else if (item) {
        const changes = kind === "rename" ? { name } : kind === "move"
          ? { product_id: targetProduct || null, parent_id: targetFolder || null } : {};
        await post(`${endpoint}/${item.id}/${kind}`, { revision: item.revision, ...changes });
        onSaved(kind === "move" ? "已移动" : kind === "remove" ? "已移出" : "已重命名");
      }
    } catch (caught) {
      setError((caught as Error).message);
      setBusy(false);
    }
  }

  return <Dialog open onOpenChange={open => { if (!open && !busy) onClose(); }}>
    <DialogContent className={"library-dialog " + (kind === "link" ? "library-picker" : "")} showCloseButton={!busy}>
      <DialogHeader>
        <DialogTitle>{labels[kind]}</DialogTitle>
        {kind === "add" && <DialogDescription>{action.document.filename}</DialogDescription>}
        {item && <DialogDescription>{nonempty ? "文件夹内还有内容，请先移出其中的文件和子文件夹。" : kind === "remove"
          ? (item.document_id ? `移出「${item.name}」后，原件仍保留在文件档案中。` : `移出空文件夹「${item.name}」？`)
          : kind === "rename" && item.document_id ? "仅修改显示名称，下载时保留原文件名。"
          : kind === "move" && targetProduct !== productId ? "仅移动资料夹中的内容，原件的档案归属保持不变。" : item.name}</DialogDescription>}
      </DialogHeader>
      <form onSubmit={event => { event.preventDefault(); void save(); }}>
        {kind === "link" && <ArchivePicker path={base + "/documents"} revision={revision} selected={chosen} onSelect={setChosen}
          existing={new Set(entries.filter(entry => entry.parent_id === parentId).map(entry => entry.document_id))} />}
        {(kind === "folders" || kind === "rename") && <Input aria-label="名称" placeholder="输入名称" required maxLength={255}
          value={name} onFocus={event => event.target.select()} onChange={event => setName(event.target.value)} />}
        {(kind === "move" || kind === "add") && <><select aria-label={kind === "move" ? "移动到公司或产品" : "选择公司或产品"}
          value={targetProduct} disabled={busy}
          onChange={event => { setTargetProduct(event.target.value); setTargetFolder(""); setError(""); }}>
          <option value="">公司资料</option>
          {products.map(p => <option key={p.id} value={p.id}>{p.name} · {p.code}</option>)}
        </select>
        <select aria-label="目标文件夹" value={targetFolder} onChange={event => { setTargetFolder(event.target.value); setError(""); }} disabled={busy || target.loading || !!target.error}>
          <option value="">{target.loading ? "正在读取…" : "根目录"}</option>
          {folders.map(folder => <option key={folder.id} value={folder.id}>{folder.name}</option>)}
        </select></>}
        {alreadyAdded && <p role="status">这份文件已在目标文件夹中。</p>}
        <ErrorNote error={error || target.error} />
        <div className="library-confirm">
          <Button type="button" variant="ghost" disabled={busy} onClick={onClose}>取消</Button>
          <Button type="submit" variant={kind === "remove" ? "destructive" : "default"} disabled={submitDisabled}>
            {kind === "add" ? "添加" : kind === "link" ? `添加所选文件（${chosen.length}）` : kind === "move" ? "移动" : kind === "remove" ? "确认移出" : "保存"}
          </Button>
        </div>
      </form>
    </DialogContent>
  </Dialog>;
}
