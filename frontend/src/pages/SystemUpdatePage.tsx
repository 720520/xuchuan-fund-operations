import { useEffect, useRef, useState } from "react";
import { ArrowUpCircle, CheckCircle2, RefreshCw, Server, ShieldCheck } from "lucide-react";
import { api, timestamp } from "../api";
import { Button } from "../components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "../components/ui/dialog";
import { ErrorNote, PageTitle, Status } from "../components/workspace-primitives";
import "../system-update.css";

type UpdateState = {
  enabled: boolean;
  message?: string;
  branch?: string;
  current?: string;
  release?: { target: string; available: boolean; checked_at: string; changes: string[] } | null;
  job?: {
    id: string; kind: "check" | "update"; status: "running" | "succeeded" | "failed" | "interrupted";
    phase: string; started_at: string; finished_at: string | null; message: string;
  } | null;
};

const phases = [
  ["prepare", "准备更新"], ["build", "构建新版本"], ["backup", "停写与备份"],
  ["migrate", "迁移数据"], ["restart", "重启与健康检查"], ["complete", "更新完成"],
];

export function SystemUpdatePage({ managerId }: { managerId: string }) {
  const [state, setState] = useState<UpdateState>();
  const [error, setError] = useState<string>();
  const [offline, setOffline] = useState(false);
  const [pending, setPending] = useState(false);
  const [confirmation, setConfirmation] = useState<string>();
  const mutating = useRef(false);
  const path = `/managers/${managerId}/system-update`;

  useEffect(() => {
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    let controller: AbortController;
    async function poll() {
      if (!mutating.current) {
        controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 8000);
        try {
          const next = await api<UpdateState>(path, { signal: controller.signal });
          if (!disposed && !mutating.current) { setState(next); setOffline(false); }
        } catch {
          if (!disposed) setOffline(true);
        } finally { clearTimeout(timeout); }
      }
      if (!disposed) timer = setTimeout(poll, 3000);
    }
    void poll();
    return () => { disposed = true; clearTimeout(timer); controller?.abort(); };
  }, [path]);

  async function submit(action: "check" | "start", target?: string) {
    mutating.current = true;
    setPending(true); setError(undefined); setConfirmation(undefined);
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    try {
      const next = await api<UpdateState>(`${path}/${action}`, {
        method: "POST", signal: controller.signal,
        body: action === "start" ? JSON.stringify({ target, confirmed: true }) : undefined,
      });
      setState(next); setOffline(false);
    } catch (failure) {
      setError(`${(failure as Error).message}。页面会继续查询任务状态，请勿重复提交。`);
    } finally {
      clearTimeout(timeout); mutating.current = false; setPending(false);
    }
  }

  const running = state?.job?.status === "running";
  const disabled = !state?.enabled || pending || running || offline;
  const failed = state?.job?.status === "failed" || state?.job?.status === "interrupted";
  const phaseIndex = phases.findIndex(([phase]) => phase === state?.job?.phase);

  return <>
    <PageTitle eyebrow="SYSTEM UPDATES" title="系统更新" text="发布新版本，保留现有账号、业务数据与附件。更新会影响本服务器上的所有牌照。">
      <Button variant="outline" disabled={disabled} onClick={() => void submit("check")}>
        <RefreshCw className={running && state?.job?.kind === "check" ? "update-spin" : ""} />
        {running && state?.job?.kind === "check" ? "正在检查" : "检查更新"}
      </Button>
    </PageTitle>
    <ErrorNote error={error} />
    {offline && <div className="callout" role="status"><Server size={20} /><div>
      <strong>{running && state?.job?.kind === "update" ? "正在等待系统恢复连接" : "暂时无法连接更新服务"}</strong>
      <p>页面每 3 秒自动重试。更新期间服务可能短暂中断，宿主机任务会继续执行。若长时间未恢复，请联系部署管理员查看任务日志。</p>
    </div></div>}
    {!state && !offline && <p role="status" className="muted">正在读取更新状态……</p>}
    {state && !state.enabled && <section className="panel update-panel"><h2>尚未启用网页更新</h2><p>{state.message}</p></section>}
    {state?.enabled && <>
      <section className="panel update-panel">
        <div className="panel-head"><h2>版本信息</h2><Status state={state.release?.available ? "open" : "completed"} text={state.release ? (state.release.available ? "有新版本" : "已是最新版本") : "等待检查"} /></div>
        <dl className="update-versions">
          <div><dt>当前部署版本</dt><dd title={state.current || ""}>{state.current?.slice(0, 12) || "检查后显示"}</dd></div>
          <div><dt>发布分支</dt><dd>{state.branch}</dd></div>
          <div><dt>最新版本</dt><dd title={state.release?.target}>{state.release?.target.slice(0, 12) || "尚未检查"}</dd></div>
          <div><dt>最近检查</dt><dd>{state.release ? timestamp(state.release.checked_at) : "尚未检查"}</dd></div>
        </dl>
        {state.release?.available && <div className="update-release">
          <h3>更新记录</h3>
          <ul>{state.release.changes.map((change, index) => <li key={index}>{change}</li>)}</ul>
          <p className="muted">最多显示最近 20 条提交记录。请在非办公时段更新，并确保服务器备份空间充足。</p>
          <Button disabled={disabled} onClick={() => setConfirmation(state.release!.target)}><ArrowUpCircle />备份并更新</Button>
        </div>}
      </section>
      {state.job && <section className="panel update-panel panel-spaced" aria-live="polite">
        <div className="panel-head"><h2>{state.job.kind === "check" ? "版本检查" : "更新进度"}</h2>
          <Status state={failed ? "review" : running ? "open" : "completed"} text={failed ? "需要处理" : running ? "进行中" : "已完成"} /></div>
        {state.job.kind === "update" && <ol className="update-steps">{phases.map(([phase, label], index) =>
          <li key={phase} className={index === phaseIndex ? "active" : index < phaseIndex ? "done" : ""} aria-current={index === phaseIndex ? "step" : undefined}>
            {index < phaseIndex || state.job?.status === "succeeded" ? <CheckCircle2 size={18} /> : <span className="update-step-number">{index + 1}</span>}{label}
          </li>)}</ol>}
        <p>{state.job.message || (state.job.kind === "check" ? "正在连接发布仓库，请稍候……" : "更新已交给宿主机执行。关闭此页面不会取消任务。")}</p>
        <p className="muted">开始：{timestamp(state.job.started_at)}{state.job.finished_at && ` · 结束：${timestamp(state.job.finished_at)}`}</p>
        <small className="muted">任务编号：{state.job.id}</small>
        {state.job.kind === "update" && state.job.status === "succeeded" && <div className="update-reload"><Button variant="outline" onClick={() => window.location.reload()}>刷新页面，使用新版本</Button></div>}
      </section>}
    </>}
    <div className="callout"><ShieldCheck size={20} /><div><strong>先备份，再更新</strong><p>系统会先构建新版本，再暂停写入并备份数据、附件和配置。备份通过后才执行迁移；更新失败时，请按备份恢复流程处理。</p></div></div>
    <Dialog open={Boolean(confirmation)} onOpenChange={(open) => { if (!open) setConfirmation(undefined); }}>
      <DialogContent>
        <DialogHeader><DialogTitle>确认备份并更新</DialogTitle><DialogDescription>
          将更新到版本 {confirmation?.slice(0, 12)}。本服务器所有牌照将短暂停服，请确认其他人员已保存工作。任务开始后不能从网页取消。
        </DialogDescription></DialogHeader>
        <DialogFooter><Button variant="outline" onClick={() => setConfirmation(undefined)}>暂不更新</Button>
          <Button disabled={disabled} onClick={() => void submit("start", confirmation)}>确认，开始更新</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  </>;
}
