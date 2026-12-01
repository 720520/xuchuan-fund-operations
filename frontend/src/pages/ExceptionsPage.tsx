import { ChevronRight, Mail } from "lucide-react";
import { useState } from "react";

import { post, taskLabel, timestamp, type Task } from "../api";
import { useQueryResource } from "../query-resource";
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
  managerId: string;
  revision: number;
  canRetryExtraction: boolean;
  onUpdated: () => void;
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
  managerId,
  revision,
  canRetryExtraction,
  onUpdated,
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
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [batchError, setBatchError] = useState("");
  const [reload, setReload] = useState(0);
  const batch = useQueryResource<{ count: number; limit: number }>(
    canRetryExtraction && !showResolved ? `/managers/${managerId}/archive-extractions/pending-retry` : null, revision + reload);
  const retryCount = Math.min(batch.data?.count ?? 0, batch.data?.limit ?? 500);
  async function retryExtractions() {
    if (busy || batch.loading || batch.error || tasksError || !retryCount) return;
    setBusy(true); setMessage(""); setBatchError("");
    try {
      const result = await post<{ queued: number; skipped: number }>(`/managers/${managerId}/archive-extractions/retry-batch`, { scope: "pending_exceptions" });
      setMessage(result.queued ? `已提交 ${result.queued} 个压缩包（含历史待办）。后台解压成功后，对应事项会自动移入“已解决”。${result.skipped ? `另有 ${result.skipped} 项状态已更新，已跳过。` : ""}` : "没有可重试的解压任务，可能已由其他人提交。");
      onUpdated();
    } catch (cause) {
      setBatchError(cause instanceof Error ? cause.message : "批量提交失败，请刷新后重试");
    } finally { setBusy(false); setReload(value => value + 1); }
  }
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
        <div className="row-actions">
          {!showResolved && canRetryExtraction && <Button disabled={busy || batch.loading || Boolean(batch.error || tasksError) || !retryCount} onClick={() => void retryExtractions()}>
            {busy ? "正在提交…" : `批量重新解压（${retryCount}）`}
          </Button>}
          <Button variant="outline" disabled={busy} onClick={() => { setReload(value => value + 1); onUpdated(); }}>刷新清单</Button>
          <span className="muted">{managerName} · 共享队列</span>
        </div>
      </div>
      {!showResolved && canRetryExtraction && <>
        <p className="muted">覆盖当前牌照全部日期的解压待办，每次最多 {batch.data?.limit ?? 500} 个；需要密码的压缩包请单独处理。其他类型的异常仍需查看依据后办理。</p>
        <ErrorNote error={batchError || batch.error} />
        {message && <p className="inline-note" role="status">{message}</p>}
      </>}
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
