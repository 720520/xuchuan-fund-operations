import { ProductOpeningCard } from "./product-opening-card";
import { openingRuleLabel } from "./opening-rule";
import { useState } from "react";
import { put, useResource, type Doc, type Product, type ProductOperationRulePayload } from "./api";
import { Button } from "./components/ui/button";
import { Field } from "./forms";
import { Input } from "./components/ui/input";
import { ErrorNote } from "./components/workspace-primitives";

export function ProductOperationCard({ product, isAdmin, revision, onSaved }: {
  product: Product; managerId: string; documents: Doc[]; canWrite: boolean; isAdmin: boolean; revision: number; onSaved: () => void;
}) {
  const state = useResource<ProductOperationRulePayload>(`/products/${product.id}/operation-rules`, revision);
  const active = state.data?.versions.find(item => item.status === "active");
  const [editing, setEditing] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const [form, setForm] = useState({ base_version_id: null as string | null, months: [] as number[], day: "", term: "" });
  function edit() {
    setForm({ base_version_id: active?.id || null, months: active?.disclosure_months || [], day: active?.disclosure_day?.toString() || "", term: active?.term_end || "" });
    setEditing(true); setError("");
  }
  return <div className="product-operation-card">
    <ProductOpeningCard productId={product.id} active={active} isAdmin={isAdmin} loading={state.loading || Boolean(state.error)} revision={revision} onSaved={onSaved} />
    <section className="panel"><div className="panel-head"><div><h2>产品提醒</h2><p>设置披露和到期提醒，保存后自动更新待办。</p></div>{isAdmin && <Button variant="outline" disabled={busy || state.loading || Boolean(state.error)} onClick={edit}>编辑提醒</Button>}</div>
      <ErrorNote error={error || state.error} />
      {!editing && <dl className="operation-rule-summary"><div><dt>披露提醒</dt><dd>{active?.disclosure_day ? `${active.disclosure_months.join("、")} 月 ${active.disclosure_day} 日` : "未设置"}</dd></div><div><dt>产品到期</dt><dd>{active?.term_end || "未设置"}</dd></div></dl>}
      <p className="muted">净值收件频率统一在产品的“应收设置”中维护。</p>
      {editing && <form className="live-form" onSubmit={async event => {
        event.preventDefault(); if (busy) return; setBusy(true); setError("");
        try {
          await put(`/products/${product.id}/reminder-settings`, { base_version_id: form.base_version_id, disclosure_months: form.months, disclosure_day: form.day ? Number(form.day) : null, term_end: form.term || null });
          setEditing(false); onSaved();
        } catch (caught) { setError((caught as Error).message); } finally { setBusy(false); }
      }}>
        <fieldset className="form-field"><legend>披露提醒月份</legend><div className="weekday-checks">{Array.from({ length: 12 }, (_, index) => index + 1).map(month => <label key={month}><input type="checkbox" checked={form.months.includes(month)} onChange={event => setForm({ ...form, months: event.target.checked ? [...form.months, month].sort((a, b) => a - b) : form.months.filter(value => value !== month) })} />{month} 月</label>)}</div></fieldset>
        <div className="row-actions"><Button type="button" variant="ghost" onClick={() => setForm({ ...form, months: [3, 6, 9, 12] })}>季度</Button><Button type="button" variant="ghost" onClick={() => setForm({ ...form, months: Array.from({ length: 12 }, (_, i) => i + 1) })}>每月</Button><Button type="button" variant="ghost" onClick={() => setForm({ ...form, months: [], day: "" })}>关闭披露提醒</Button></div>
        <Field label="每月几日提醒" hint="所选月份没有该日期时，按当月最后一天提醒。"><Input aria-label="披露提醒日" type="number" min={1} max={31} required={form.months.length > 0} value={form.day} onChange={event => setForm({ ...form, day: event.target.value })} /></Field>
        <Field label="产品到期日（选填）"><Input type="date" value={form.term} onChange={event => setForm({ ...form, term: event.target.value })} /></Field>
        <div className="row-actions"><Button disabled={busy} type="submit">{busy ? "正在保存…" : "保存提醒"}</Button><Button disabled={busy} type="button" variant="ghost" onClick={() => setEditing(false)}>取消</Button></div>
      </form>}
    </section>
    {Boolean(state.data?.versions.length) && <details className="panel optional-fields"><summary>修改记录</summary><div className="rule-history">{state.data!.versions.map(item => <div key={item.id}><strong>{item.confirmed_at?.slice(0, 16).replace("T", " ") || item.effective_from}</strong><span>{item.status === "active" ? "当前设置" : "历史设置"}</span><small>赎回：{openingRuleLabel(item.redemption_rule)} · 生效：{item.effective_from} · 披露：{item.disclosure_day ? `${item.disclosure_months.join("、")} 月 ${item.disclosure_day} 日` : "未设置"} · 到期：{item.term_end || "未设置"}</small></div>)}</div></details>}
  </div>;
}
