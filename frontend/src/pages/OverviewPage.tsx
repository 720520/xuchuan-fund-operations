import type { RefObject } from "react";
import {
  Activity,
  ArrowRight,
  ChevronRight,
  CircleAlert,
  Layers3,
  Plus,
  ShieldCheck,
  Upload,
} from "lucide-react";

import { number, taskLabel, type Nav, type Product, type Task } from "../api";
import { Button } from "../components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "../components/ui/table";
import { OperationCalendar } from "../operation-calendar";

export type OverviewNavRow = {
  id: string;
  name: string;
  latest: Nav | null;
  product: Product;
  missingShare: boolean;
};

type Summary = {
  expected: number;
  received: number;
  confirmed: number;
  archived: number | null;
  processed_today: number | null;
};

type Props = {
  meName: string;
  managerId: string;
  revision: number;
  canWrite: boolean;
  canArchive: boolean;
  products: Product[];
  shareCount: number;
  effectiveShareCount: number;
  productsWithoutShares: number;
  archivedCount: number;
  pending: Task[];
  summary?: Summary;
  effectiveCheckDate: string;
  progressError?: string;
  rows: OverviewNavRow[];
  totalRows: number;
  page: number;
  pageSize: number;
  pageCount: number;
  navPanelRef: RefObject<HTMLElement | null>;
  sideRef: RefObject<HTMLDivElement | null>;
  onUpload: () => void;
  onCreateProduct: () => void;
  onCheckDate: (value: string) => void;
  onGoNav: () => void;
  onSelectNav: (row: OverviewNavRow) => void;
  onPage: (page: number) => void;
  onOpenTask: (task: Task) => void;
};

function Status({ state, text }: { state: string; text: string }) {
  return (
    <span className={`status ${state === "open" ? "amber" : state === "reversal" ? "clay" : ""}`}>
      <i />
      {text}
    </span>
  );
}

function Empty({ title, text, children }: React.PropsWithChildren<{ title: string; text: string }>) {
  return (
    <div className="live-empty">
      <Layers3 size={30} />
      <h2>{title}</h2>
      <p>{text}</p>
      {children}
    </div>
  );
}

export function OverviewPage(props: Props) {
  const {
    meName,
    managerId,
    revision,
    canWrite,
    canArchive,
    products,
    shareCount,
    effectiveShareCount,
    productsWithoutShares,
    archivedCount,
    pending,
    summary,
    effectiveCheckDate,
    progressError,
    rows,
    totalRows,
    page,
    pageSize,
    pageCount,
    navPanelRef,
    sideRef,
    onUpload,
    onCreateProduct,
    onCheckDate,
    onGoNav,
    onSelectNav,
    onPage,
    onOpenTask,
  } = props;
  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">A CLEARER DAY, AHEAD</div>
          <h1>{meName}，工作从容一些。</h1>
          <p>每日净值，资料归档，以及需要你确认的事项。</p>
        </div>
        <div className="heading-buttons">
          {canWrite && (
            <Button className="primary-action" onClick={onUpload}>
              <Upload size={15} />上传材料
            </Button>
          )}
        </div>
      </div>
      <div className="metrics">
        <div><span>在管产品</span><strong>{products.length}<small>只</small></strong><p>当前可查看范围</p></div>
        <div>
          <span>已有有效净值</span>
          <strong>{effectiveShareCount}<small>/ {shareCount} 类份额</small></strong>
          <p>{productsWithoutShares ? `${productsWithoutShares} 只产品尚未建立份额` : "按各份额独立记录"}</p>
        </div>
        <div><span>等待处理</span><strong>{pending.length}<small>项</small></strong><p>牌照内全员共享处理</p></div>
        <div><span>归档材料</span><strong>{canArchive ? archivedCount : "—"}<small>份</small></strong><p>归档总数 · 含原始邮件与附件</p></div>
      </div>
      <section className="receipt-progress">
        <div><Activity size={17} /><strong>今日处理进度</strong><span>今日写入 / 确认事件 {summary?.processed_today ?? 0} 次</span></div>
        <label>
          核对估值日{" "}
          <input type="date" value={effectiveCheckDate} onChange={(event) => event.target.value && onCheckDate(event.target.value)} />
        </label>
        {progressError && <p role="alert" className="form-error">{progressError}</p>}
        <div className="progress-track"><div style={{ width: `${summary?.expected ? (summary.confirmed / summary.expected) * 100 : 0}%` }} /></div>
        <small>指定估值日：应收 {summary?.expected ?? 0} 类份额 · 已收到 {summary?.received ?? 0} · 已有效确认 {summary?.confirmed ?? 0}。按交易日历和日／周频规则统计；收到材料不代表净值已确认。</small>
      </section>
      <div className="live-overview-grid">
        <section className="panel" ref={navPanelRef}>
          <div className="panel-head">
            <div><h2>净值，一目了然</h2><p>全部在管产品及其份额的最新有效数据</p></div>
            <Button variant="ghost" onClick={onGoNav}>查看全部<ArrowRight size={14} /></Button>
          </div>
          {totalRows ? (
            <>
              <Table>
                <TableHeader><TableRow><TableHead>产品 / 份额</TableHead><TableHead>单位净值</TableHead><TableHead>估值日期</TableHead><TableHead>状态</TableHead></TableRow></TableHeader>
                <TableBody>
                  {rows.map((row) => (
                    <TableRow key={row.id}>
                      <TableCell><button className="text-link" onClick={() => onSelectNav(row)}>{row.product.name}</button><small className="block-sub">{row.name} · {row.product.code}</small></TableCell>
                      <TableCell className="numeric">{row.missingShare ? "—" : number(row.latest?.unit_nav)}</TableCell>
                      <TableCell>{row.latest?.valuation_date || "—"}</TableCell>
                      <TableCell><Status state={row.latest?.reversal ? "reversal" : row.latest ? "completed" : "open"} text={row.latest?.reversal ? "反账后" : row.missingShare ? "待建立份额" : row.latest ? "已确认" : "等待净值"} /></TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <div className="table-footer overview-nav-pagination">
                <span>第 {page * pageSize + 1}–{Math.min((page + 1) * pageSize, totalRows)} 条，共 {totalRows} 条</span>
                {pageCount > 1 && <div className="row-actions"><Button variant="ghost" disabled={page === 0} onClick={() => onPage(Math.max(0, page - 1))}>上一页</Button><Button variant="ghost" disabled={page >= pageCount - 1} onClick={() => onPage(Math.min(pageCount - 1, page + 1))}>下一页</Button></div>}
              </div>
            </>
          ) : (
            <Empty title="从第一只产品开始" text="当前没有在管产品；新建产品台账或上传托管附件后会显示在这里。">
              {canWrite && <Button variant="outline" onClick={onCreateProduct}><Plus size={14} />创建产品</Button>}
            </Empty>
          )}
        </section>
        <div className="overview-side" ref={sideRef}>
          <OperationCalendar managerId={managerId} revision={revision} />
          <section className="panel">
            <div className="panel-head"><div><h2>需要你关注</h2><p>异常有出处，处理有留痕</p></div><CircleAlert size={18} /></div>
            {pending.length ? (
              <div className="task-peek">
                {pending.slice(0, 4).map((task) => <button key={task.id} onClick={() => onOpenTask(task)}><span className="task-dot" /><span><strong>{taskLabel(task.kind)}</strong><small>{task.product_name} · {task.valuation_date || "请核对材料"}</small></span><ChevronRight size={14} /></button>)}
              </div>
            ) : <Empty title="暂无待处理事项" text="收到材料后，异常与未确认内容会汇集在这里。" />}
          </section>
        </div>
      </div>
      <div className="callout"><ShieldCheck size={19} /><div><strong>每一个数字，都应有来处。</strong><p>此工作台使用真实持久化数据。邮件原件、上传附件、处理账号与净值历史版本均分别保留。</p></div></div>
    </>
  );
}
