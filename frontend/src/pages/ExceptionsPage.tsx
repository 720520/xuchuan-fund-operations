import { ChevronRight, Mail } from "lucide-react";

import { taskLabel, timestamp, type Task } from "../api";
import { type ReceiptPolicy } from "../receipt-settings";
import { Empty, ErrorNote, PageTitle, Status } from "../components/workspace-primitives";
import { Button } from "../components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "../components/ui/table";

type ExceptionsPageProps = {
  canWrite: boolean;
  canArchive: boolean;
  canReadInvestors: boolean;
  managerName: string;
  tasks: Task[];
  tasksError?: string;
  receipt?: ReceiptPolicy;
  receiptError?: string;
  showResolved: boolean;
  onShowResolved: (showResolved: boolean) => void;
  onCheckReceipts: () => void;
  onOpenMail: (mailItemId: string) => void;
  onOpenTask: (task: Task) => void;
};

export function ExceptionsPage({
  canWrite,
  canArchive,
  canReadInvestors,
  managerName,
  tasks,
  tasksError,
  receipt,
  receiptError,
  showResolved,
  onShowResolved,
  onCheckReceipts,
  onOpenMail,
  onOpenTask,
}: ExceptionsPageProps) {
  const pending = tasks.filter((task) => task.status !== "resolved");
  const resolved = tasks.filter((task) => task.status === "resolved");
  const visibleTasks = showResolved ? resolved : pending;

  return (
    <>
      <PageTitle
        eyebrow="A LITTLE ATTENTION, A LOT OF CLARITY"
        title="异常中心"
        text="当前牌照全员共享处理，无需领取；每个结论都有账号、有依据。"
      >
        {canWrite && (
          <Button variant="outline" onClick={onCheckReceipts}>
            检查应收材料
          </Button>
        )}
      </PageTitle>
      <ErrorNote error={tasksError} />
      <ErrorNote
        error={receiptError || receipt?.error || receipt?.calendar_error || undefined}
      />
      <p className="inline-note">
        自动应收：{receipt?.enabled ? "已启用" : "未启用，请在组织与权限配置"}。15:00
        截止；下一交易日 {receipt?.followup_time || "09:00"}
        仍缺件时提示核查。最近检查：
        {receipt?.last_checked_at ? timestamp(receipt.last_checked_at) : "尚未执行"}。
      </p>
      <div className="toolbar">
        <div className="view-tabs">
          <button className={!showResolved ? "current" : ""} onClick={() => onShowResolved(false)}>
            待处理 {pending.length}
          </button>
          <button className={showResolved ? "current" : ""} onClick={() => onShowResolved(true)}>
            已解决 {resolved.length}
          </button>
        </div>
        <span className="muted">{managerName} · 共享队列</span>
      </div>
      <section className="panel">
        {visibleTasks.length ? (
          <Table>
            <TableHeader>
              <TableRow>
                {["事项", "产品 / 估值日", "状态", "创建时间", "操作"].map((label) => (
                  <TableHead key={label}>{label}</TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {visibleTasks.map((task) => (
                <TableRow key={task.id}>
                  <TableCell>
                    <strong>
                      {task.kind === "missing"
                        ? task.payload.stage === "followup"
                          ? "持续缺件 · 请核查托管补发"
                          : "净值材料迟到"
                        : taskLabel(task.kind, task.payload)}
                    </strong>
                    <small className="block-sub">
                      {task.payload.errors?.[0]?.reason ||
                        task.payload.errors?.[0]?.message ||
                        task.payload.error ||
                        "查看依据后处理"}
                    </small>
                  </TableCell>
                  <TableCell>
                    {task.product_name}
                    <small className="block-sub">{task.valuation_date || "待识别"}</small>
                  </TableCell>
                  <TableCell>
                    <Status state={task.status} />
                  </TableCell>
                  <TableCell>{timestamp(task.created_at)}</TableCell>
                  <TableCell>
                    <div className="row-actions">
                      {task.mail_item_id &&
                        canArchive &&
                        (task.mail_item_category !== "investor_redemption" || canReadInvestors) && (
                          <Button variant="ghost" onClick={() => onOpenMail(task.mail_item_id!)}>
                            <Mail size={13} />
                            原始邮件
                          </Button>
                        )}
                      <Button variant="ghost" onClick={() => onOpenTask(task)}>
                        查看与处理
                        <ChevronRight size={13} />
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <Empty
            title="这里暂时没有待办"
            text="缺失、冲突和解析异常会自动汇集，已解决事项仍可追溯。"
          />
        )}
      </section>
    </>
  );
}
