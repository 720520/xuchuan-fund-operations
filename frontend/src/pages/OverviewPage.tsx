import { useState } from "react";
import { Activity, ArrowRight, ChevronRight, ListChecks, Plus, Upload } from "lucide-react";
import { taskLabel, type Product, type Task } from "../api";
import { Button } from "../components/ui/button";
import { Empty } from "../components/workspace-primitives";
import { ProductCards } from "../components/product-cards";
import { OperationCalendar } from "../operation-calendar";
import { shanghaiDay, upcomingProducts } from "../product-overview";

type Props = {
  managerId: string; revision: number; canWrite: boolean; products: Product[]; loading: boolean; tasks: Task[];
  summary?: { expected: number; received: number; confirmed: number; processed_today: number | null };
  effectiveCheckDate: string; progressError?: string;
  onUpload: () => void; onCreateProduct: () => void; onCheckDate: (value: string) => void;
  onProducts: () => void; onSelectProduct: (product: Product) => void; onTasks: () => void; onOpenTask: (task: Task) => void;
};

export function OverviewPage(props: Props) {
  const [taskPage, setTaskPage] = useState(0), [taskMode, setTaskMode] = useState("pending");
  const today = shanghaiDay();
  const pending = props.tasks.filter(t => t.status !== "resolved");
  const taskRows = props.tasks.filter(t => taskMode === "pending" ? t.status !== "resolved" : t.status === "resolved");
  const taskPages = Math.max(1, Math.ceil(taskRows.length / 4)), currentTaskPage = Math.min(taskPage, taskPages - 1);
  return <div className="operations-home">
    <div className="page-heading"><div><div className="eyebrow">{new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", dateStyle: "full" }).format(new Date())}</div><h1>运营工作台</h1><p>处理每日事项，掌握开放安排，随时查阅产品。</p></div><div className="heading-buttons">{props.canWrite && <Button variant="outline" onClick={props.onUpload}><Upload size={15} />上传材料</Button>}<Button variant="outline" onClick={props.onProducts}>查看产品<ArrowRight size={15} /></Button></div></div>
    <div className="operations-counts"><div><strong>{props.products.length}</strong><span>只在管产品</span></div><div><strong>{pending.length}</strong><span>项待处理</span></div><div><strong>{upcomingProducts(props.products, today).length}</strong><span>只近期开放</span></div></div>
    <div className="operations-primary">
      <section className="panel daily-tasks"><div className="panel-head"><div><h2><ListChecks size={17} />每日待办</h2><p>当前未完成事项，包含历史待办</p></div><Button variant="ghost" onClick={props.onTasks}>全部<ArrowRight size={14} /></Button></div>
        <div className="daily-task-tabs"><button aria-pressed={taskMode === "pending"} onClick={() => { setTaskMode("pending"); setTaskPage(0); }}>待处理 {pending.length}</button><button aria-pressed={taskMode === "resolved"} onClick={() => { setTaskMode("resolved"); setTaskPage(0); }}>已处理 {props.tasks.length - pending.length}</button></div>
        {taskRows.length ? <div className="task-peek">{taskRows.slice(currentTaskPage * 4, currentTaskPage * 4 + 4).map(task => <button key={task.id} onClick={() => props.onOpenTask(task)}><span className="task-dot" /><span><strong>{taskLabel(task.kind)}</strong><small>{task.product_name || "待识别产品"} · {task.valuation_date || "请核对材料"}</small>{task.payload.due_date && <small>应收截止 {task.payload.due_date} {task.payload.cutoff || "15:00"}</small>}</span><ChevronRight size={15} /></button>)}</div> : <Empty title={taskMode === "pending" ? "暂无待处理事项" : "暂无已处理事项"} text="异常与待确认内容沿用真实业务流程处理并留痕。" />}
        <div className="daily-task-footer"><span>处理结论记录实际账号</span><div className="row-actions"><Button variant="ghost" size="sm" disabled={!currentTaskPage} onClick={() => setTaskPage(currentTaskPage - 1)}>上一页</Button><span>{currentTaskPage + 1} / {taskPages}</span><Button variant="ghost" size="sm" disabled={currentTaskPage >= taskPages - 1} onClick={() => setTaskPage(currentTaskPage + 1)}>下一页</Button></div></div>
      </section>
      <OperationCalendar managerId={props.managerId} revision={props.revision} products={props.products} onProduct={props.onSelectProduct} />
    </div>
    <section className="home-product-section"><div className="product-section-heading"><div><h2>产品总览</h2><p>{props.products.length} 只在管 · 向下滚动浏览</p></div><Button variant="ghost" onClick={props.onProducts}>全部产品<ArrowRight size={15} /></Button></div>
      {props.products.length ? <ProductCards products={props.products} onSelect={props.onSelectProduct} /> : <Empty title={props.loading ? "正在读取产品…" : "从第一只产品开始"} text="创建产品或确认托管附件中的候选产品后，会显示在这里。">{props.canWrite && <Button variant="outline" onClick={props.onCreateProduct}><Plus size={14} />创建产品</Button>}</Empty>}
    </section>
    <details className="receipt-progress-disclosure"><summary><Activity size={16} />净值接收与核对进度 <span>已确认 {props.summary?.confirmed ?? "—"} / 应收 {props.summary?.expected ?? "—"}</span></summary><section className="receipt-progress"><label>核对估值日 <input type="date" value={props.effectiveCheckDate} onChange={e => e.target.value && props.onCheckDate(e.target.value)} /></label>{props.progressError && <p role="alert" className="form-error">{props.progressError}</p>}<small>指定估值日：应收 {props.summary?.expected ?? "—"} 类份额 · 已收到 {props.summary?.received ?? "—"} · 已有效确认 {props.summary?.confirmed ?? "—"}。今日写入 / 确认事件 {props.summary?.processed_today ?? "—"} 次。收到材料不代表净值已确认。</small></section></details>
  </div>;
}
