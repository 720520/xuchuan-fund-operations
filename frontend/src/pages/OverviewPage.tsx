import { Activity, ArrowRight, Upload } from "lucide-react";
import { useState } from "react";
import { HoldingsOverviewPanel } from "../components/holdings-overview";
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
  onMore: (group: string) => void;
};

export function OverviewPage(props: Props) {
  const [section, setSection] = useState("overview");
  const today = shanghaiDay();
  return <div className="operations-home">
    {section === "work" && <div className="home-view-switch" aria-label="首页视图"><Button variant="outline" onClick={() => setSection("overview")}>牌照总览</Button><Button aria-pressed="true" onClick={() => setSection("work")}>运营待办</Button></div>}
    {section === "overview" ? <HoldingsOverviewPanel managerId={props.managerId} revision={props.revision} onOperations={() => setSection("work")} /> : <>
    <div className="page-heading"><div><div className="eyebrow">{new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", dateStyle: "full" }).format(new Date())}</div><h1>工作台</h1><p>查看待办，处理今天需要推进的事。</p></div><div className="heading-buttons">{props.canWrite && <Button variant="outline" onClick={props.onUpload}><Upload size={15} />上传材料</Button>}<Button variant="outline" onClick={props.onProducts}>查看产品<ArrowRight size={15} /></Button></div></div>
    <OperationWorkbench data={props.workbench} tasks={props.tasks} today={today} loading={props.loading} error={props.workbenchError} canWrite={props.canWrite} onSaved={props.onWorkbenchSaved} onOpen={props.onOpenWorkbench} onOpenTask={props.onOpenTask} onMore={props.onMore} />
    <details className="receipt-progress-disclosure"><summary><Activity size={16} />净值接收与核对进度 <span>已确认 {props.summary?.confirmed ?? "—"} / 应收 {props.summary?.expected ?? "—"}</span></summary><section className="receipt-progress"><label>核对估值日 <input type="date" value={props.effectiveCheckDate} onChange={e => e.target.value && props.onCheckDate(e.target.value)} /></label>{props.progressError && <p role="alert" className="form-error">{props.progressError}</p>}<small>指定估值日：应收 {props.summary?.expected ?? "—"} 类份额 · 已收到 {props.summary?.received ?? "—"} · 已有效确认 {props.summary?.confirmed ?? "—"}。收到材料不代表净值已确认。</small></section></details>
    </>}
  </div>;
}
