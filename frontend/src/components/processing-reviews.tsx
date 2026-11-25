import { useState } from "react";
import { taskLabel, timestamp, type Task } from "../api";
import { useQueryResource } from "../query-resource";
import { Button } from "./ui/button";
import { Empty, ErrorNote } from "./workspace-primitives";

export type ProcessingStage = "extraction" | "valuation" | "position" | "parse";
export type ProcessingReviewSelection = { day: string; stage: ProcessingStage | "all" };
type ReviewItem = {
  stage: ProcessingStage; label: string; document_id: string; filename: string;
  updated_at: string; reason: string; handled: boolean; issues: Task[];
};
type ReviewPage = { items: ReviewItem[]; total: number; limit: number; offset: number; date: string };

export function ProcessingReviews({ managerId, selection, revision, canDownload, onOpenTask, onOpenExceptions }: {
  managerId: string; selection: ProcessingReviewSelection; revision: number; canDownload: boolean;
  onOpenTask: (task: Task) => void; onOpenExceptions: () => void;
}) {
  const [stage, setStage] = useState(selection.stage);
  const [offset, setOffset] = useState(0);
  const [reload, setReload] = useState(0);
  const params = new URLSearchParams({ day: selection.day, stage, limit: "20", offset: String(offset) });
  const state = useQueryResource<ReviewPage>(`/managers/${managerId}/processing-reviews?${params}`, revision + reload);
  return <section className="processing-reviews" aria-label="后台处理核对清单">
    <p className="inline-note">{selection.day}（北京时间）的需核对处理结果，与顶部统计口径相同。100% 表示后台处理结束；人工办理沿用原有异常流程。已处理的事项会明确标记，原解析结果保留。</p>
    <div className="list-tools">
      <label>处理类型 <select aria-label="筛选后台核对类型" value={stage} onChange={event => { setStage(event.target.value as typeof stage); setOffset(0); }}>
        <option value="all">全部类型</option><option value="extraction">压缩包解压</option><option value="valuation">估值导入</option><option value="position">持仓导入</option><option value="parse">净值解析</option>
      </select></label>
      <Button variant="outline" onClick={() => setReload(value => value + 1)}>刷新清单</Button>
    </div>
    <ErrorNote error={state.error} />
    {state.loading && <p role="status">正在读取对应材料…</p>}
    {!state.loading && !state.error && !state.data?.items.length && <Empty title="当前范围没有需核对结果" text="任务可能已重试成功或状态已更新。历史待办可到异常中心查看。" />}
    {state.data?.items.map(item => <article className="processing-review-item" key={`${item.stage}:${item.document_id}`}>
      <strong>{item.filename}</strong>
      <small>{item.label} · {timestamp(item.updated_at)} · {item.handled ? "关联事项已处理，保留原结果" : "需核对"}</small>
      <p>{item.reason}</p>
      <div className="row-actions">
        {item.issues.filter(issue => issue.status !== "resolved").map(issue => <Button key={issue.id} variant="outline" disabled={state.loading || Boolean(state.error)} onClick={() => onOpenTask(issue)}>查看与处理 · {taskLabel(issue.kind, issue.payload)}</Button>)}
        {canDownload && <a className="text-link" href={`/api/documents/${item.document_id}/download`}>下载原始材料</a>}
      </div>
      {item.issues.some(issue => issue.status === "resolved") && <small>已处理：{item.issues.filter(issue => issue.status === "resolved").map(issue => taskLabel(issue.kind, issue.payload)).join("、")}。无需重复办理。</small>}
      {!item.issues.length && <small>尚无关联办理事项，可核查原件或在异常中心查看相关记录；此入口不会创建新待办。</small>}
    </article>)}
    <div className="table-footer">
      <span>共 {state.data?.total ?? "—"} 份 · 第 {offset / 20 + 1} 页</span>
      <div className="row-actions">
        <Button variant="ghost" disabled={offset === 0 || state.loading} onClick={() => setOffset(value => Math.max(0, value - 20))}>上一页</Button>
        <Button variant="ghost" disabled={!state.data || offset + 20 >= state.data.total || state.loading} onClick={() => setOffset(value => value + 20)}>下一页</Button>
      </div>
    </div>
    <Button variant="ghost" onClick={onOpenExceptions}>查看全部历史异常</Button>
  </section>;
}
