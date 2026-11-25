import { useEffect, useState } from "react";
import { post, timestamp } from "../api";
import { useQueryResource } from "../query-resource";
import { Button } from "./ui/button";
import { Empty, ErrorNote } from "./workspace-primitives";

type ImportStatus = "queued" | "retry_wait" | "succeeded" | "needs_review" | "unsupported";
type ImportRow = {
  row_number: number; status: "imported" | "duplicate" | "error";
  snapshot_id?: string | null; error_code?: string; message?: string;
};
type ImportJob = {
  id: string; document_id: string; filename: string; source_mail_item_id: string | null;
  status: ImportStatus; attempts: number; total_attempts: number; retry_round: number;
  next_retry_at: string | null; last_attempt_at: string | null; completed_at: string | null;
  error_code: string | null; error_message: string | null; revision: number;
  summary: { imported_rows: number; duplicate_rows: number; issue_rows: number };
  rows: ImportRow[];
};
type ImportPage = { items: ImportJob[]; total: number; limit: number; offset: number };
const labels: Record<ImportStatus, string> = {
  queued: "等待导入", retry_wait: "等待自动重试", succeeded: "导入成功",
  needs_review: "待核对", unsupported: "不支持的表格",
};

export function PositionImportPanel({ managerId, revision, canWrite, canDownload, documentId, onOpenMail }: {
  managerId: string; revision: number; canWrite: boolean; canDownload: boolean;
  documentId?: string; onOpenMail: (id: string) => void;
}) {
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const [selectedId, setSelectedId] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const params = new URLSearchParams({ limit: "50", offset: String(offset) });
  if (status) params.set("status", status);
  if (documentId) params.set("document_id", documentId);
  const list = useQueryResource<ImportPage>(`/managers/${managerId}/position-import-jobs?${params}`, revision + refresh);
  const activeId = selectedId || (documentId ? list.data?.items[0]?.id : "");
  const detail = useQueryResource<ImportJob>(activeId ? `/position-import-jobs/${activeId}` : null, revision + refresh);
  const job = detail.data;
  const waiting = list.data?.items.some(item => item.status === "queued" || item.status === "retry_wait") ||
    job?.status === "queued" || job?.status === "retry_wait";
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setInterval(() => setRefresh(value => value + 1), 10000);
    return () => window.clearInterval(timer);
  }, [waiting]);

  async function retry() {
    if (!job || busy) return;
    setBusy(true); setError("");
    try {
      await post(`/position-import-jobs/${job.id}/retry`, { revision: job.revision });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "重新排队失败，请刷新后重试。");
    } finally {
      setBusy(false); setRefresh(value => value + 1);
    }
  }

  return <section className="position-import-panel" aria-label="持仓附件导入记录">
    <div className="panel-head"><div><h3>持仓附件导入</h3><p>临时故障最多尝试 3 次；业务数据问题修正后可重新排队，已成功的行会保留。</p></div>
      <Button variant="outline" onClick={() => setRefresh(value => value + 1)}>刷新导入记录</Button></div>
    <ErrorNote error={error || list.error || detail.error} />
    {!documentId && <div className="list-tools"><label>处理状态 <select aria-label="筛选导入状态" value={status} onChange={event => { setStatus(event.target.value); setOffset(0); }}>
      <option value="">全部状态</option>{Object.entries(labels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </select></label><span>共 {list.data?.total ?? "—"} 份</span></div>}
    {list.loading && <p role="status">正在读取导入记录…</p>}
    {!list.loading && !list.error && !list.data?.items.length && <Empty title="暂无导入记录" text="后台发现符合条件的持仓附件后会建立记录。普通上传不会因此强制解析。" />}
    {list.data?.items.map(item => <div className="panel-head" key={item.id}>
      <div><strong>{item.filename}</strong><p>{labels[item.status]} · 新增 {item.summary.imported_rows} · 重复 {item.summary.duplicate_rows} · 异常 {item.summary.issue_rows}</p></div>
      <Button variant="ghost" onClick={() => { setSelectedId(item.id); setError(""); }}>查看导入结果</Button>
    </div>)}
    {!documentId && (list.data?.total || 0) > 50 && <div className="row-actions">
      <Button variant="outline" disabled={offset === 0 || list.loading} onClick={() => setOffset(value => Math.max(0, value - 50))}>上一页</Button>
      <span>第 {offset / 50 + 1} 页</span><Button variant="outline" disabled={list.loading || offset + 50 >= (list.data?.total || 0)} onClick={() => setOffset(value => value + 50)}>下一页</Button>
    </div>}
    {job && <div className="panel position-import-result">
      <h4>{job.filename} · {labels[job.status]}</h4>
      <p>最近处理：{job.last_attempt_at ? timestamp(job.last_attempt_at) : "尚未处理"}；第 {job.retry_round} 轮已尝试 {job.attempts} 次，累计 {job.total_attempts} 次。</p>
      {job.next_retry_at && job.status === "retry_wait" && <p>下次尝试：{timestamp(job.next_retry_at)}</p>}
      {job.error_message && <p className="parse-error">{job.error_message}</p>}
      <div className="row-actions">
        {job.source_mail_item_id && <Button variant="outline" onClick={() => onOpenMail(job.source_mail_item_id!)}>查看来源邮件</Button>}
        {canDownload && <a className="text-link" href={`/api/documents/${job.document_id}/download`}>下载来源原件</a>}
        {canWrite && ["needs_review", "unsupported"].includes(job.status) && <Button disabled={busy || detail.loading} onClick={() => void retry()}>{busy ? "正在排队…" : "问题已处理，重新排队"}</Button>}
      </div>
      {job.status === "unsupported" && <p className="inline-note">不完整表头不会生成持仓。原件内容错误时请上传更正文件，旧原件保持不变。</p>}
      {!!job.rows?.length && <details><summary>查看逐行结果（{job.rows.length} 行）</summary><ImportRows key={`${job.id}:${job.revision}`} rows={job.rows} /></details>}
    </div>}
  </section>;
}

function ImportRows({ rows }: { rows: ImportRow[] }) {
  const [count, setCount] = useState(100);
  const sorted = [...rows].sort((a, b) => Number(b.status === "error") - Number(a.status === "error") || a.row_number - b.row_number);
  return <><div className="table-scroll"><table><thead><tr><th>原表行号</th><th>结果</th><th>说明</th></tr></thead><tbody>{sorted.slice(0, count).map(row => <tr key={row.row_number}><td>{row.row_number}</td><td>{row.status === "imported" ? "已新增" : row.status === "duplicate" ? "重复，已保留现有快照" : "待核对"}</td><td>{row.message || "—"}</td></tr>)}</tbody></table></div>
    {count < rows.length && <Button variant="ghost" onClick={() => setCount(value => value + 100)}>继续显示 100 行</Button>}</>;
}
