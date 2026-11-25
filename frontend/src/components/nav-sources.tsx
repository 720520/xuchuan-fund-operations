import { useState } from "react";
import { api, timestamp } from "../api";

type Sources = { sources: {
  document_id: string; filename: string; row_key: string; received_at: string;
  sender: string | null;
  origins: { mailbox: string; address: string | null; folder: string }[];
  fields: { field: string; label: string; value: string }[];
}[] };

export function NavSources({ recordId, canDownload }: { recordId: string; canDownload: boolean }) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<Sources>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  async function toggle() {
    setOpen(!open);
    if (open || data || loading) return;
    setLoading(true);
    setError("");
    try { setData(await api<Sources>(`/nav/${recordId}/sources`)); }
    catch (e) { setError(e instanceof Error ? e.message : "来源读取失败，请重试"); }
    finally { setLoading(false); }
  }
  return <div>
    <button type="button" className="text-link" aria-expanded={open} onClick={() => void toggle()}>
      {open ? "收起依据" : "查看字段依据"}
    </button>
    {open && <div style={{ minWidth: 280, maxWidth: 520, whiteSpace: "normal" }}>
      {loading && <p>正在读取来源…</p>}
      {error && <p role="alert">{error}</p>}
      {data?.sources.length === 0 && <p>人工录入，无附件依据；操作人见本行记录。</p>}
      {data?.sources.map((source) => <div key={`${source.document_id}:${source.row_key}`} style={{ padding: "12px 0" }}>
        {canDownload ? <a className="text-link" href={`/api/documents/${source.document_id}/download`}>{source.filename}</a> : <span>{source.filename}</span>}
        <small className="block-sub">原表位置：{source.row_key || "人工补录"}</small>
        {source.origins.map((origin) => <small className="block-sub" key={`${origin.mailbox}:${origin.folder}`}>
          {origin.mailbox} · {origin.address} · {origin.folder}
        </small>)}
        <small className="block-sub">{source.sender || "归档原件"} · {timestamp(source.received_at)}</small>
        {source.fields.map((field) => <div key={field.field}>{field.label}：{field.value}</div>)}
      </div>)}
    </div>}
  </div>;
}
