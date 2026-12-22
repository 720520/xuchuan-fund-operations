import { useRef, useState } from "react";
import { Upload } from "lucide-react";
import { api, type Product, type Investor } from "../api";
import { Button } from "./ui/button";

type Entry = { key: string; file: File; status: "waiting" | "saving" | "saved" | "error"; message: string };
export function SimpleUpload({ managerId, products, investors, initialProductId, initialInvestorId, onSaved, onBusyChange, uploadUrl, done }: {
  managerId: string; products: Product[]; investors: Investor[];
  initialProductId?: string; initialInvestorId?: string; uploadUrl?: string; onSaved?: () => void; onBusyChange?: (busy: boolean) => void; done: () => void;
}) {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const saving = useRef(false);
  const nextKey = useRef(0);
  const product = products.find(item => item.id === initialProductId);
  const investor = investors.find(item => item.id === initialInvestorId);
  async function upload(batch: Entry[]) {
    if (saving.current || !batch.length) return;
    saving.current = true; setBusy(true); onBusyChange?.(true); setError("");
    let saved = false;
    const update = (key: string, status: Entry["status"], message: string) => setEntries(current => current.map(item => item.key === key ? { ...item, status, message } : item));
    try {
      for (const entry of batch) {
        update(entry.key, "saving", "正在保存…");
        try {
          if (!entry.file.size) throw new Error("文件为空，请重新选择");
          if (entry.file.size > 25 * 1024 * 1024) throw new Error("文件超过 25 MiB，请选择较小的文件");
          const body = new FormData();
          body.set("file", entry.file); body.set("save_only", "true");
          if (initialProductId) body.set("product_id", initialProductId);
          if (initialInvestorId) body.set("investor_id", initialInvestorId);
          const result = await api<{ id: string; duplicate: boolean }>(uploadUrl || `/managers/${managerId}/documents`, { method: "POST", body });
          update(entry.key, "saved", result.duplicate ? "已保存过，使用已有记录" : /\.(zip|rar|7z|tar|gz|tgz|bz2|tbz2|xz|txz|zst)$/i.test(entry.file.name) ? "原包已保存，等待后台解压" : "已保存");
          saved = true;
        } catch (caught) { update(entry.key, "error", (caught as Error).message); }
      }
    } finally { saving.current = false; setBusy(false); onBusyChange?.(false); if (saved) onSaved?.(); }
  }
  function choose(files: File[]) {
    if (saving.current) return;
    if (files.length > 100) { setError("每批最多选择 100 个文件"); return; }
    const batch: Entry[] = files.map(file => ({ key: String(nextKey.current++), file, status: "waiting", message: "等待保存" }));
    setEntries(current => [...current, ...batch]);
    void upload(batch);
  }
  return <div className="live-form simple-upload">
    {(initialProductId || initialInvestorId) && <p className="inline-note">保存到：{product?.name || investor?.display_name || "当前资料目录"}</p>}
    <label className={`live-dropzone ${busy ? "is-busy" : ""}`} onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); choose(Array.from(event.dataTransfer.files)); }}>
      <Upload size={27} /><strong>{busy ? "正在上传保存…" : "点击选择文件，或拖到这里"}</strong><span>选中后自动保存 · 可多选 · 单份上限 25 MiB</span>
      <input aria-label="选择上传文件" type="file" multiple disabled={busy} onChange={event => { choose(Array.from(event.target.files || [])); event.target.value = ""; }} />
    </label>
    <p className="muted">保留原文件，无需分类或确认。压缩包由后台自动解压；普通上传不自动写入业务数据。</p>
    {error && <p role="alert">{error}</p>}
    <ul className="simple-upload-results" aria-live="polite">{entries.map(entry => <li key={entry.key}><strong>{entry.file.name}</strong><span className={entry.status === "error" ? "form-error" : ""}>{entry.message}</span>{entry.status === "error" && <Button variant="outline" disabled={busy} onClick={() => void upload([entry])}>重试</Button>}</li>)}</ul>
    <Button type="button" disabled={busy} onClick={done}>{entries.some(entry => entry.status === "saved") ? "完成" : "关闭"}</Button>
  </div>;
}
