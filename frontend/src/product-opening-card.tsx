import { useEffect, useState } from "react";
import { CalendarDays } from "lucide-react";
import { api, put, type FixedOpeningRule, type ProductOperationRule } from "./api";
import { Button } from "./components/ui/button";
import { Input } from "./components/ui/input";
import { ErrorNote } from "./components/workspace-primitives";
import { Field } from "./forms";
import { useQueryResource } from "./query-resource";
import { openingDateLabel, openingRuleLabel, shanghaiToday, weekdays, type OpeningOccurrence, type OpeningSchedule } from "./opening-rule";

const defaults: FixedOpeningRule = { mode: "none", weekdays: [4], day: 15, month_end: false, short_month_policy: "month_end", calendar_basis: "trading_day", holiday_policy: "postpone", same_week_only: false, nth: null, quarter_month: 3, business_days: null, cutoff: "15:00" };
type Draft = { base_version_id: string | null; effective_from: string; redemption_rule: FixedOpeningRule; source_note: string };
type Preview = { items: OpeningOccurrence[]; notices: string[] };

export function ProductOpeningCard({ productId, active, isAdmin, loading, revision, onSaved }: {
  productId: string; active?: ProductOperationRule; isAdmin: boolean; loading: boolean; revision: number; onSaved: () => void;
}) {
  const [draft, setDraft] = useState<Draft | null>(null), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null), [previewError, setPreviewError] = useState(""), [previewLoading, setPreviewLoading] = useState(false);
  const saved = useQueryResource<OpeningSchedule>(`/products/${productId}/opening-dates?start=${shanghaiToday()}&days=180`, revision);
  const serialized = draft ? JSON.stringify(draft) : null;
  useEffect(() => {
    if (!serialized) { setPreview(null); setPreviewError(""); setPreviewLoading(false); return; }
    const controller = new AbortController(); let live = true;
    setPreview(null); setPreviewError(""); setPreviewLoading(true);
    const timer = setTimeout(() => {
      api<Preview>(`/products/${productId}/opening-preview`, { method: "POST", body: serialized, signal: controller.signal })
        .then(result => { if (live) setPreview(result); })
        .catch(caught => { if (live) setPreviewError(caught.message); })
        .finally(() => { if (live) setPreviewLoading(false); });
    }, 300);
    return () => { live = false; controller.abort(); clearTimeout(timer); };
  }, [serialized, productId]);
  const config = draft?.redemption_rule || active?.redemption_rule;
  function edit() {
    setDraft({ base_version_id: active?.id || null, effective_from: active && active.effective_from > shanghaiToday() ? active.effective_from : shanghaiToday(), redemption_rule: { ...defaults, ...active?.redemption_rule }, source_note: "" });
    setError("");
  }
  function change(value: Partial<FixedOpeningRule>) { setDraft(previous => previous ? { ...previous, redemption_rule: { ...previous.redemption_rule, ...value } } : previous); }
  const displayed = draft ? preview : saved.data;
  return <section className="panel opening-settings-card">
    <div className="panel-head"><div className="opening-heading"><div className="opening-icon"><CalendarDays size={23} /></div><div><h2>赎回开放日</h2><p>维护产品开放安排，新建赎回时自动提供可关联日期。</p></div></div>{isAdmin && !draft && <Button variant="outline" disabled={loading} onClick={edit}>设置开放日</Button>}</div>
    <ErrorNote error={error} />
    {!draft && <dl className="opening-summary"><div><dt>开放频率</dt><dd>{openingRuleLabel(config)}</dd></div><div><dt>非开放日处理</dt><dd>{config && !["none", "manual"].includes(config.mode) ? config.holiday_policy === "postpone" ? "顺延至下一有效日" : "跳过本次" : "—"}<small>{config?.mode !== "none" && config ? config.calendar_basis === "workday" ? "按法定工作日 · 含调休工作日" : "按证券交易日 · 周末不开市" : "由管理员按产品约定设置"}</small></dd></div><div><dt>版本生效</dt><dd>{active?.effective_from || "—"}<small>{active ? `第 ${active.version_no} 版${active.effective_from > shanghaiToday() ? " · 待生效" : ""}` : "已有业务记录保持原样"}</small></dd></div></dl>}
    {active?.share_class_ids.length ? <p className="opening-notice">现有规则适用于 {active.share_class_ids.length} 个指定份额类别，业务录入时请选择对应类别。</p> : null}
    {draft && <form className="live-form opening-settings-form" onSubmit={async event => {
      event.preventDefault(); if (busy) return; setBusy(true); setError("");
      try { await put(`/products/${productId}/opening-settings`, draft); setDraft(null); onSaved(); }
      catch (caught) { setError((caught as Error).message); } finally { setBusy(false); }
    }}>
      <fieldset disabled={busy} className="opening-fields">
        <div className="field-pair"><Field label="开放频率"><select value={draft.redemption_rule.mode} onChange={event => change({ mode: event.target.value as FixedOpeningRule["mode"], day: draft.redemption_rule.day || 15, quarter_month: draft.redemption_rule.quarter_month || 3, weekdays: draft.redemption_rule.weekdays.length ? draft.redemption_rule.weekdays : [4] })}>
          <option value="none">暂不设置</option><option value="weekly">周开</option><option value="monthly">月开</option><option value="quarterly">季开</option><option value="manual">按临时开放通知</option>
          {draft.redemption_rule.mode === "monthly_nth_weekday" && <option value="monthly_nth_weekday">每月第 N 个星期（已有规则）</option>}
          {draft.redemption_rule.mode === "quarterly_first_n_trading_days" && <option value="quarterly_first_n_trading_days">季度前 N 个交易日（已有规则）</option>}
        </select></Field><Field label="生效日期" hint="新版本按生效日期使用，已存档的业务不会被自动改动。"><Input type="date" required min={active?.effective_from} value={draft.effective_from} onChange={event => setDraft({ ...draft, effective_from: event.target.value })} /></Field></div>
        {draft.redemption_rule.mode === "weekly" && <fieldset className="opening-weekdays"><legend>每周开放日</legend><div>{weekdays.map((label, day) => <label key={day} className={draft.redemption_rule.weekdays.includes(day) ? "selected" : ""}><input type="checkbox" checked={draft.redemption_rule.weekdays.includes(day)} onChange={event => change({ weekdays: event.target.checked ? [...draft.redemption_rule.weekdays, day].sort() : draft.redemption_rule.weekdays.filter(value => value !== day) })} /><span>{label}</span></label>)}</div></fieldset>}
        {["monthly", "quarterly"].includes(draft.redemption_rule.mode) && <div className="opening-date-config">
          {draft.redemption_rule.mode === "quarterly" && <Field label="季度内月份"><select value={draft.redemption_rule.quarter_month || 3} onChange={event => change({ quarter_month: Number(event.target.value) })}>{[1, 2, 3].map(month => <option key={month} value={month}>第 {month} 个月（{[month, month+3, month+6, month+9].join("、")} 月）</option>)}</select></Field>}
          <div className="field-pair"><Field label="日期方式"><select value={draft.redemption_rule.month_end ? "end" : "fixed"} onChange={event => change({ month_end: event.target.value === "end", day: draft.redemption_rule.day || 15 })}><option value="fixed">固定几号</option><option value="end">当月最后一天</option></select></Field>
            {!draft.redemption_rule.month_end && <Field label="每月几号"><Input type="number" min={1} max={31} required value={draft.redemption_rule.day || ""} onChange={event => change({ day: event.target.value ? Number(event.target.value) : null })} /></Field>}
          </div>
          {!draft.redemption_rule.month_end && <Field label="当月没有该日期时"><select value={draft.redemption_rule.short_month_policy || "month_end"} onChange={event => change({ short_month_policy: event.target.value as "month_end" | "skip" })}><option value="month_end">以当月最后一天为基准，再按节假日规则处理</option><option value="skip">跳过该月</option></select></Field>}
        </div>}
        {!["none", "manual"].includes(draft.redemption_rule.mode) && <div className="field-pair"><Field label="日历口径"><select value={draft.redemption_rule.calendar_basis || "trading_day"} onChange={event => change({ calendar_basis: event.target.value as "trading_day" | "workday" })}><option value="trading_day">证券交易日（周末不开市）</option><option value="workday">法定工作日（包含调休工作日）</option></select></Field><Field label="遇非开放日"><select value={draft.redemption_rule.holiday_policy} onChange={event => change({ holiday_policy: event.target.value as "postpone" | "skip", same_week_only: false })}><option value="postpone">顺延至下一有效日</option><option value="skip">跳过本次</option></select></Field></div>}
        {draft.redemption_rule.same_week_only && <label className="opening-notice"><input type="checkbox" checked onChange={() => change({ same_week_only: false })} /> 已有规则限制仅在同一周内顺延，取消勾选可跨周。</label>}
        <details className="optional-fields"><summary>规则说明（选填）</summary><Field label="规则依据或备注"><textarea rows={2} maxLength={4000} value={draft.source_note} placeholder="例如：按基金合同约定，每月 15 日开放" onChange={event => setDraft({ ...draft, source_note: event.target.value })} /></Field></details>
      </fieldset>
      <div className="row-actions"><Button type="submit" disabled={busy}>{busy ? "正在保存…" : "保存开放规则"}</Button><Button type="button" variant="ghost" disabled={busy} onClick={() => setDraft(null)}>取消</Button></div>
    </form>}
    <div className="opening-preview"><div className="opening-preview-title"><strong>{draft ? "规则预览" : "近期开放日"}</strong><span>{draft && previewLoading || !draft && saved.loading ? "正在计算…" : "展示未来 180 天内最近 8 次"}</span></div>
      <ErrorNote error={draft ? previewError : saved.error} />
      <div className="opening-date-list">{displayed?.items.slice(0, 8).map(item => <div key={item.date}><strong>{item.date}</strong><small>{openingDateLabel(item).split(" · ")[1] || "按规则开放"}</small></div>)}</div>
      {displayed && !displayed.items.length && <p className="muted">暂无可计算日期，业务记录仍可暂不关联开放日。</p>}
      {displayed?.notices.map(note => <p className="opening-notice" key={note}>{note}</p>)}
    </div>
    <p className="opening-footnote">日期用于业务记录与归档关联。确认日期、金额和份额按实际材料补录。</p>
  </section>;
}
