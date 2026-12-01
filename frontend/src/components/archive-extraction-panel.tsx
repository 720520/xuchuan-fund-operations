import { useEffect, useState } from "react";
import { post, timestamp, useResource, type ArchiveExtraction } from "../api";
import { Button } from "./ui/button";
import { ErrorNote } from "./workspace-primitives";

export function ArchiveExtractionPanel({jobId, canWrite, canDownload, onUpdated}: {
  jobId: string; canWrite: boolean; canDownload: boolean; onUpdated: () => void;
}) {
  const [revision, setRevision] = useState(0), [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const state = useResource<ArchiveExtraction>(`/archive-extractions/${jobId}`, revision);
  const job = state.data;
  useEffect(() => {
    if (job?.status !== "queued") return;
    const timer = window.setInterval(() => setRevision(value => value + 1), 4000);
    return () => window.clearInterval(timer);
  }, [job?.status]);
  async function retry() {
    if (!job || busy) return;
    setBusy(true); setError("");
    try {
      await post(`/archive-extractions/${job.id}/retry`, {revision: job.revision, password: password || null});
      setPassword(""); setRevision(value => value + 1);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "重新排队失败，请刷新后重试");
      setRevision(value => value + 1);
    } finally {setBusy(false);}
  }
  return <section className="task-detail archive-extraction-panel">
    <ErrorNote error={state.error || error} />
    {!job ? <p>正在读取解压结果…</p> : <>
      <div className="task-context"><strong>附件解压</strong><span>{({queued:"附件处理中",succeeded:"解压完成",needs_review:"需要处理"})[job.status]}</span></div>
      <h3>{job.filename}</h3>
      <p>已保存 {job.success_count} 份文件 · 尝试 {job.attempts} 次</p>
      {Boolean(job.empty_count) && <p>另有 {job.empty_count} 个空文件已记录，原包中可查，不影响其他文件归档。</p>}
      <p className="inline-note">原压缩包完整保留。已成功解出的文件可直接使用，重试不会重复归档。</p>
      {job.error && <p className="parse-error">{job.error}</p>}
      {job.status === "needs_review" && job.failures.length > 0 && <ul>{job.failures.map((entry,index) => <li key={index}><strong>{entry.filename}</strong>：{entry.reason}</li>)}</ul>}
      <small className="muted">最近更新：{timestamp(job.updated_at)}</small>
      <div className="row-actions">{canDownload && <a className="text-link" href={`/api/documents/${job.document_id}/download`}>下载原压缩包</a>}</div>
      {canWrite && job.status === "needs_review" && <form onSubmit={event => {event.preventDefault(); void retry();}}>
        {job.error?.includes("密码") && <label className="field"><span>压缩包密码</span><input type="password" autoComplete="off" maxLength={256} value={password} onChange={event => setPassword(event.target.value)} placeholder="仅用于本次解压" /></label>}
        <Button type="submit" disabled={busy}>{busy ? "正在排队…" : "重新解压"}</Button>
      </form>}
      {job.status === "queued" && <p role="status" className="inline-note">后台正在处理，无需保持此窗口打开。</p>}
      {job.status === "succeeded" && <><p className="inline-note">对应解压待办已自动关闭。</p><Button onClick={onUpdated}>完成</Button></>}
    </>}
  </section>;
}
