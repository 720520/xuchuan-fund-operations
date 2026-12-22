import { Activity, ArrowRight, Upload } from "lucide-react";
import { type OperationWorkItem, type OperationsWorkbench, type Task } from "../api";
import { Button } from "../components/ui/button";
import { shanghaiDay } from "../product-overview";
import { OperationWorkbench } from "../operation-workbench";

type Props = {
  managerId: string; revision: number;
  canWrite: boolean; loading: boolean; tasks: Task[];
  summary?: { expected: number; received: number; confirmed: number; processed_today: number | null };
  effectiveCheckDate: string; progressError?: string; workbenchError?: string;
  workbench?: OperationsWorkbench; onWorkbenchSaved: () => void; onOpenWorkbench: (item: OperationWorkItem) => void;
  onUpload: () => void; onCheckDate: (value: string) => void;
  onProducts: () => void; onOpenTask: (task: Task) => void;
  calendarWarning?: string | null;
};

export function OverviewPage(props: Props) {
  const today = props.workbench?.as_of || shanghaiDay();
  return <div className="operations-home">
    <div className="page-heading"><div><div className="eyebrow">{new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", dateStyle: "full" }).format(new Date(today))}</div><h1>运营待办</h1><p>近期运营事项与未处理异常，逾期优先。</p></div><div className="heading-buttons">{props.canWrite && <Button variant="outline" onClick={props.onUpload}><Upload size={15} />上传材料</Button>}<Button variant="outline" onClick={props.onProducts}>查看产品<ArrowRight size={15} /></Button></div></div>
    {props.calendarWarning && <p className="inline-note" role="status">{props.calendarWarning}</p>}
    {props.progressError && <p role="alert" className="form-error">{props.progressError}</p>}
    <OperationWorkbench managerId={props.managerId} revision={props.revision} data={props.workbench} tasks={props.tasks} today={today} loading={props.loading} error={props.workbenchError} canWrite={props.canWrite} onSaved={props.onWorkbenchSaved} onOpen={props.onOpenWorkbench} onOpenTask={props.onOpenTask} />
    <details className="receipt-progress-disclosure"><summary><Activity size={16} />净值接收与核对进度 <span>已确认 {props.summary?.confirmed ?? "—"} / 应收 {props.summary?.expected ?? "—"}</span></summary><section className="receipt-progress"><label>核对估值日 <input type="date" value={props.effectiveCheckDate} onChange={e => e.target.value && props.onCheckDate(e.target.value)} /></label><small>指定估值日：应收 {props.summary?.expected ?? "—"} 类份额 · 已收到 {props.summary?.received ?? "—"} · 已有效确认 {props.summary?.confirmed ?? "—"}。收到材料不代表净值已确认。</small></section></details>
  </div>;
}
