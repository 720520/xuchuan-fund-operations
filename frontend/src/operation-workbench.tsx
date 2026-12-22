import { useEffect, useMemo, useState } from "react";
import { Check, ChevronRight, Clock3 } from "lucide-react";
import { put, taskLabel, useResource, type OperationWorkItem, type OperationsWorkbench, type Task } from "./api";
import { workbenchEntries, filterWorkbench, type WorkbenchFilter, type WorkbenchTag } from "./workbench-items";
import { Button } from "./components/ui/button";
import { Empty, ErrorNote } from "./components/workspace-primitives";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "./components/ui/dialog";

const filters: [WorkbenchFilter, string][] = [["all", "全部待办"], ["today", "今天"], ["next_7_days", "未来 7 天"], ["waiting_external", "等待反馈"]];
const tags: [WorkbenchTag, string][] = [["overdue", "逾期"], ["missing_materials", "缺件"], ["pending_mail", "邮件"], ["batchable", "可批量处理"]];
const waitingLabel: Record<string, string> = { custodian: "托管机构", registrar: "登记机构", investor: "投资者" };
const groupLabels: Record<string, string> = { today: "今天", next_7_days: "未来 7 天", waiting_external: "等待反馈", missing_materials: "缺件", overdue: "逾期", pending_mail: "邮件" };

type GroupKey = keyof OperationsWorkbench["groups"];

export function OperationWorkbench({ managerId, revision, data, tasks, today, loading, error, canWrite, onSaved, onOpen, onOpenTask }: {
  managerId: string; revision: number;
  data?: OperationsWorkbench; tasks: Task[]; today: string; loading: boolean; error?: string;
  canWrite: boolean; onSaved: () => void; onOpen: (item: OperationWorkItem) => void;
  onOpenTask: (task: Task) => void;
}) {
  const [filter, setFilter] = useState<WorkbenchFilter>("all");
  const [tag, setTag] = useState<WorkbenchTag | "">("");
  const [page, setPage] = useState(0);
  const [editing, setEditing] = useState<{ item: OperationWorkItem; status: "completed" | "waiting" } | null>(null);
  const [saving, setSaving] = useState(false), [saveError, setSaveError] = useState("");
  const [group, setGroup] = useState<GroupKey | "">("");
  const [groupPage, setGroupPage] = useState(0);
  const pageSize = 10;
  const full = useResource<OperationsWorkbench>(group
    ? `/managers/${managerId}/operations-workbench?group=${group}&limit_per_group=${pageSize}&offset=${groupPage * pageSize}` : null, revision);
  const entries = useMemo(() => workbenchEntries(data, tasks, today), [data, tasks, today]);
  const rows = group ? workbenchEntries(full.data, [], today) : filterWorkbench(entries, filter, tag, today);
  const count = group ? full.data?.counts[group] ?? data?.counts[group] : rows.length;
  const pages = Math.max(1, Math.ceil((count ?? 0) / pageSize));
  const currentPage = group ? groupPage : Math.min(page, pages - 1);
  const move = group ? setGroupPage : setPage;
  const pageRows = group ? rows : rows.slice(currentPage * pageSize, (currentPage + 1) * pageSize);
  const truncated = Object.entries(data?.truncated || {}).filter(([key, value]) => value && key !== "batchable");
  const readError = group ? full.error : error;
  const reading = group ? full.loading : loading;
  useEffect(() => {
    if (group && full.data && groupPage >= pages) setGroupPage(pages - 1);
  }, [group, full.data, groupPage, pages]);
  function edit(item: OperationWorkItem, status: "completed" | "waiting") {
    setSaveError(""); setEditing({ item, status });
  }
  async function complete(item: OperationWorkItem) {
    if (saving) return;
    setSaving(true); setSaveError("");
    try {
      await put(`/operation-work-items/${item.id}`, { revision: item.revision, status: "completed", waiting_on: null });
      onSaved();
    } catch (caught) { setSaveError((caught as Error).message); }
    finally { setSaving(false); }
  }
  return <section className="operations-workbench" aria-label="统一待办">
    <ErrorNote error={readError || (!editing ? saveError : "")} />
    {group ? <div className="row-actions">
      <Button variant="outline" size="sm" onClick={() => setGroup("")}>返回统一待办</Button>
      <strong>{groupLabels[group]} · 分组明细</strong>
    </div> : <>
    <div className="view-tabs" aria-label="待办时间筛选">{filters.map(([key, label]) => <button key={key} className={filter === key ? "current" : ""} aria-pressed={filter === key} onClick={() => { setFilter(key); setPage(0); }}>{label}</button>)}</div>
    <div className="workbench-tags" aria-label="待办类型筛选">{tags.map(([key, label]) => <button key={key} aria-pressed={tag === key} onClick={() => { setTag(tag === key ? "" : key); setPage(0); }}>{label}</button>)}{tag && <button onClick={() => { setTag(""); setPage(0); }}>清除类型筛选</button>}</div>
    </>}
    {!group && truncated.length > 0 && <div className="workbench-overflow">
      <p>以下分组仅展示前 20 项，点击可逐页查看并处理全部事项。</p>
      {truncated.map(([key]) => <Button key={key} size="sm" variant="outline" onClick={() => { setGroup(key as GroupKey); setGroupPage(0); }}>
        {groupLabels[key]} · 共 {data!.counts[key as GroupKey]} 项<ChevronRight size={14} />
      </Button>)}
    </div>}
    <div className="panel unified-work-list">
      {pageRows.map(entry => {
        const { item, task } = entry;
        const title = task ? task.payload.position_change_id ? task.payload.reason === "position_missing" ? "持仓表未列示 · 待核实" : `份额变化 · ${task.payload.stage === "needs_document" ? "待补确认单" : "待核对确认单"}` : taskLabel(task.kind, task.payload) : item!.title;
        const subject = task ? task.kind === "archive_extraction" ? task.payload.filename || "附件解压异常" : task.product_name || task.investor_name : item?.product_name;
        const nextStep = task ? "核对并处理" : item?.source === "mail" ? "查看跟进" : item?.source === "opening_batch" ? "补齐资料" : "查看安排";
        return <article className="unified-work-row" key={entry.key}>
          <button className="unified-work-link" onClick={() => task ? onOpenTask(task) : onOpen(item!)}>
            <span className="unified-work-copy"><strong>{title}</strong><small>{subject || (item?.source === "mail" ? item.subtitle || "邮件跟进" : "待核对归属")}{entry.date && ` · ${entry.date}`}{item?.due_at && ` ${item.due_at.slice(11, 16)}`}{item?.waiting_on && ` · 等待${waitingLabel[item.waiting_on] || item.waiting_on}`}</small>
              {item?.uncertain && <small>待确认：{item.uncertainty_reason}</small>}
              <span className="workbench-row-tags">{tags.filter(([key]) => entry.groups.has(key)).map(([key, label]) => <span key={key} className={key}>{label}</span>)}</span>
            </span><span className="workbench-next">{nextStep}<ChevronRight size={15} /></span>
          </button>
          {canWrite && item?.source === "work_item" && Boolean(item.revision) && <div className="workbench-actions">
            <Button size="sm" variant="ghost" disabled={saving || reading} onClick={() => edit(item, "waiting")}><Clock3 size={14} />记录等待</Button>
            <Button size="sm" variant="outline" disabled={saving || reading} onClick={() => void complete(item)}><Check size={14} />完成</Button>
          </div>}
        </article>;
      })}
      {!pageRows.length && <Empty title={reading ? "正在读取待办…" : readError ? "待办未完整加载" : "当前筛选下暂无待办"} text={readError ? "请刷新重试，已加载的事项仍可处理。" : "可切换时间或类型筛选，历史异常结论在处理记录中查询。"} />}
      <div className="daily-task-footer">
        <span>{group ? "分组共" : truncated.length || error || reading ? "当前已加载" : "当前筛选"} {count ?? "—"} 项</span>
        <div className="row-actions">
          <Button variant="ghost" size="sm" disabled={!currentPage || reading} onClick={() => move(currentPage - 1)}>上一页</Button>
          <span>{currentPage + 1} / {pages}</span>
          <Button variant="ghost" size="sm" disabled={currentPage >= pages - 1 || reading} onClick={() => move(currentPage + 1)}>下一页</Button>
        </div>
      </div>
    </div>
    <Dialog open={Boolean(editing)} onOpenChange={open => { if (!open && !saving) setEditing(null); }}>
      <DialogContent><DialogHeader><DialogTitle>{editing?.status === "waiting" ? "记录等待反馈" : "完成事项"}</DialogTitle><DialogDescription>{editing?.item.title}</DialogDescription></DialogHeader>
        <form className="live-form" onSubmit={async event => {
          event.preventDefault();
          if (!editing || saving) return;
          const form = new FormData(event.currentTarget);
          const reason = String(form.get("reason") || "").trim();
          setSaving(true); setSaveError("");
          try {
            await put(`/operation-work-items/${editing.item.id}`, { revision: editing.item.revision, status: editing.status, waiting_on: editing.status === "waiting" ? form.get("waiting_on") : null, reason });
            setEditing(null); onSaved();
          } catch (caught) { setSaveError((caught as Error).message); }
          finally { setSaving(false); }
        }}>
          {editing?.status === "waiting" && <label>等待对象<select name="waiting_on" defaultValue={editing.item.waiting_on || "custodian"}><option value="custodian">托管机构</option><option value="registrar">登记机构</option><option value="investor">投资者</option></select></label>}
          <label>备注（选填）<textarea name="reason" maxLength={2000} rows={3} /></label>
          <ErrorNote error={saveError} /><Button type="submit" disabled={saving || reading}>{saving ? "正在保存…" : "保存"}</Button>
        </form>
      </DialogContent>
    </Dialog>
  </section>;
}
