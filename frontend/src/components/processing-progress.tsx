import { useState } from "react";
import { Activity, ChevronDown, CircleAlert, RefreshCw } from "lucide-react";
import { timestamp } from "../api";
import { useQueryResource } from "../query-resource";
import "../processing-progress.css";
import type { ProcessingReviewSelection, ProcessingStage } from "./processing-reviews";

type Stage = { key: ProcessingStage; label: string; pending: number; succeeded: number; review: number; retry_wait: number };
type Progress = {
  date: string;
  updated_at: string;
  stages: Stage[];
  mail_overall: {
    total: number | null; known_total: number; parsed: number;
    scanned_mailboxes: number; pending_mailboxes: number; updated_at: string | null;
  };
  worker: {
    state: "running" | "idle" | "error" | "unavailable";
    phase: string | null;
    updated_at: string | null;
    mail: { processed: number; total: number | null; failed: number } | null;
  };
  mailboxes: { enabled: number; errors: number; message_errors: number; last_sync: string | null };
};

const phases: Record<string, string> = {
  starting: "正在启动", mail: "正在收取邮件", classification: "正在分类邮件",
  extraction: "正在解压附件", valuation: "正在导入估值", position: "正在导入持仓",
  parse: "正在解析净值", checks: "正在核对数据与提醒", idle: "等待下一轮检查",
};

function Meter({ value, label, text }: { value: number | null; label: string; text?: string }) {
  return <div className={`processing-meter${value === null ? " indeterminate" : ""}`}
    role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100}
    aria-valuenow={value ?? undefined} aria-valuetext={text ?? (value === null ? "总量尚未确定" : `${value}%`)}>
    <span style={value === null ? undefined : { width: `${value}%` }} />
  </div>;
}

export function ProcessingProgress({ managerId, onOpenReviews }: { managerId: string; onOpenReviews: (selection: ProcessingReviewSelection) => void }) {
  const [revision, setRevision] = useState(0);
  const { data, error, loading } = useQueryResource<Progress>(
    `/managers/${managerId}/processing-progress`, revision,
  );

  const totals = (data?.stages || []).reduce((sum, row) => ({
    pending: sum.pending + row.pending, succeeded: sum.succeeded + row.succeeded, review: sum.review + row.review,
  }), { pending: 0, succeeded: 0, review: 0 });
  const ended = totals.succeeded + totals.review;
  const total = ended + totals.pending;
  // A nonempty remaining queue must never round up to 100%.
  const percent = total ? Math.floor(ended / total * 100) : null;
  const unavailable = data?.worker.state === "unavailable";
  const failed = data?.worker.state === "error";
  const running = data?.worker.state === "running";
  const mail = data?.worker.mail;
  const overall = data?.mail_overall;
  const mailPercent = overall?.total == null ? null : overall.total === 0 ? 100 : Math.floor(overall.parsed / overall.total * 100);
  const mailText = !overall || overall.total === null
    ? `总量统计中 · 已发现 ${overall?.known_total ?? 0} 封 · 已解析归档 ${overall?.parsed ?? 0} 封`
    : `共 ${overall.total} 封 · 已解析归档 ${overall.parsed} 封 · 待解析 ${overall.total - overall.parsed} 封`;
  const mailErrors = (data?.mailboxes.errors || 0) + (data?.mailboxes.message_errors || 0);
  const scanning = running && ["starting", "mail", "classification", "checks"].includes(data?.worker.phase || "");
  const activePercent = scanning ? null : percent;
  const headline = loading ? (data ? "正在刷新进度" : "正在读取进度") : error ? "进度刷新失败" : !data ? "尚未读取进度" : unavailable ? "后台状态未更新"
    : failed ? "后台本轮处理异常" : running ? phases[data.worker.phase || ""] || "后台处理中"
    : totals.pending ? "等待后台继续处理" : totals.review || mailErrors ? "本轮已结束，部分待核对" : total ? "当前队列已处理完毕" : "暂无待处理任务";
  const warning = Boolean(error || unavailable || failed || totals.review || mailErrors);

  return <details className={`processing-panel${warning ? " has-warning" : ""}`}>
    <summary>
      <Activity size={16} aria-hidden="true" />
      <strong>后台处理</strong>
      <span className="processing-headline" role="status">{headline}</span>
      {data && !error && <>
        {data.mailboxes.enabled > 0 ? <div className="processing-mail-overall">
          <div className="processing-mail-caption"><strong>邮件总进度</strong><span>{mailText}</span>{mailPercent !== null && <b>{mailPercent}%</b>}</div>
          <Meter value={mailPercent} label="邮件总进度" text={mailText} />
        </div> : <>
          {(total > 0 || running) && <Meter value={activePercent} label={scanning ? "当前后台阶段进度" : "今日已结束处理占已知任务的比例"} />}
          {activePercent !== null && <span>{activePercent}%</span>}
        </>}
        <span className="processing-count">今日已结束 {ended} 项 · 待处理 {totals.pending} 项</span>
        {totals.review > 0 && <button type="button" className="processing-review-link" aria-label={`查看全部 ${totals.review} 份需核对处理结果`}
          onKeyDown={event => event.stopPropagation()}
          onClick={event => { event.preventDefault(); event.stopPropagation(); onOpenReviews({ day: data.date, stage: "all" }); }}>待核对 {totals.review} →</button>}
        {mailErrors > 0 && <span className="processing-warning">邮件异常 {mailErrors} 项</span>}
      </>}
      <button type="button" className="processing-refresh" aria-label="刷新进度" disabled={loading}
        onKeyDown={event => event.stopPropagation()}
        onClick={event => { event.preventDefault(); event.stopPropagation(); setRevision(value => value + 1); }}>
        <RefreshCw size={13} aria-hidden="true" />{loading ? "读取中…" : "刷新进度"}
      </button>
      <ChevronDown className="processing-chevron" size={16} aria-hidden="true" />
    </summary>
    <div className="processing-details">
      {error && <p role="alert" className="processing-warning"><CircleAlert size={14} />{error}。请点击“刷新进度”重试。{data && "以下为上次读取的记录。"}</p>}
      {(unavailable || failed) && <p className="processing-warning">{unavailable ? "暂未收到后台心跳，请检查后台处理服务是否已启动。" : "本轮后台处理发生异常，请检查后台服务；已保存的处理结果仍保留。"}</p>}
      {data && <>
        <p className="processing-scope">当前牌照 · {data.date}（北京时间）。邮件总进度覆盖所有启用邮箱配置的起始日期和文件夹范围，按邮箱、文件夹中的邮件分别计数；已解析归档表示邮件正文和附件已读取归档，附件业务解析进度见下方各任务。总量随新邮件和同步范围变化。</p>
        {overall && data.mailboxes.enabled > 0 && <p className="processing-scope">已统计 {overall.scanned_mailboxes} / {data.mailboxes.enabled} 个邮箱{overall.pending_mailboxes > 0 ? `，还有 ${overall.pending_mailboxes} 个邮箱等待扫描；连接异常的邮箱恢复后会补齐总量。` : "。"}{overall.updated_at && ` 邮件清单最早更新 ${timestamp(overall.updated_at)}。`}</p>}
        <div className="processing-stages">
          <section className="processing-stage">
            <strong>邮件收取</strong>
            <span>{mail ? mail.total === null ? "正在连接并扫描邮件…" : mail.total === 0 ? "当前文件夹没有新邮件" : `当前文件夹批次已处理 ${mail.processed} / ${mail.total} 封`
              : data.mailboxes.enabled ? `${data.mailboxes.enabled} 个邮箱已启用` : "未启用邮箱同步"}</span>
            {mail && mail.total !== 0 && <Meter value={mail.total ? Math.floor(mail.processed / mail.total * 100) : null} label="当前邮件收取批次" />}
            {mail && <small>各文件夹分批收取，总体完成情况见上方邮件总进度。{mail.failed > 0 ? ` 本批 ${mail.failed} 封失败，稍后重试。` : ""}</small>}
            {!mail && <small>{data.mailboxes.last_sync ? `最近同步 ${timestamp(data.mailboxes.last_sync)}` : "尚无同步完成记录"}</small>}
            {data.mailboxes.errors > 0 && <small className="processing-warning">{data.mailboxes.errors} 个邮箱同步异常，请在设置中检查</small>}
            {data.mailboxes.message_errors > 0 && <small className="processing-warning">{data.mailboxes.message_errors} 封邮件归档失败，等待重试或核对</small>}
          </section>
          {data.stages.map(stage => {
            const processed = stage.succeeded + stage.review;
            const count = processed + stage.pending;
            return <section className="processing-stage" key={stage.key}>
              <strong>{stage.label}</strong>
              <span>今日已结束 {processed} 项 · 待处理 {stage.pending} 项</span>
              {count > 0 && <Meter value={Math.floor(processed / count * 100)} label={`${stage.label}处理进度`} />}
              <small>成功 {stage.succeeded} · {stage.review > 0 ? <button type="button" className="processing-review-link" disabled={Boolean(error)}
                aria-label={`查看${stage.label} ${stage.review} 份需核对处理结果`}
                onClick={() => onOpenReviews({ day: data.date, stage: stage.key })}>待核对 {stage.review} →</button> : "待核对 0"}{stage.retry_wait > 0 ? ` · 等待重试 ${stage.retry_wait}` : ""}</small>
            </section>;
          })}
        </div>
        <p className="processing-scope">解压、估值、持仓、净值按已入队任务统计，任务进度为今日已结束（成功或待核对）÷（今日已结束 + 当前待处理）。后台阶段为上次读取时的系统活动。最后读取 {timestamp(data.updated_at)} · 手动刷新。</p>
      </>}
    </div>
  </details>;
}
