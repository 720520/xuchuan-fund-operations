import { useState } from "react";
import { CalendarDays } from "lucide-react";
import { Input } from "./components/ui/input";
import { Button } from "./components/ui/button";
import { useQueryResource } from "./query-resource";
import { openingDateLabel, shanghaiToday, type OpeningSchedule } from "./opening-rule";

export function BusinessOpeningFields({ productId, shareId, applicationDate, openDate, editing }: {
  productId: string; shareId: string; applicationDate?: string | null; openDate?: string | null; editing: boolean;
}) {
  const [application, setApplication] = useState(editing ? applicationDate || "" : shanghaiToday());
  const [selection, setSelection] = useState<{ value?: string; version?: string | null; validate?: boolean }>({ value: editing ? openDate || "" : undefined });
  const [refresh, setRefresh] = useState(0);
  const path = productId && application ? `/products/${productId}/opening-dates?${new URLSearchParams({ start: application, days: "366", ...(shareId ? { share_id: shareId } : {}) })}` : null;
  const state = useQueryResource<OpeningSchedule>(path, refresh);
  const automatic = selection.value === undefined;
  const selected = automatic ? (!state.loading && !state.error ? state.data?.items[0]?.date || "" : "") : selection.value || "";
  const validate = Boolean(selected && (automatic || selection.validate));
  const version = automatic ? state.data?.settings_version_id : selection.version;
  const choices = state.data?.items || [];
  return <section className="business-opening-section">
    <div className="opening-section-title"><CalendarDays size={18} /><div><h3>日期与开放日</h3><p>按材料记录申请日期，关联本次赎回对应的开放日。</p></div></div>
    <div className="field-pair">
      <label className="form-field"><span>申请日期</span><Input name="application_date" type="date" value={application} onChange={event => { setApplication(event.target.value); setSelection({}); }} /><small>新记录默认为今天；历史补录可修改，日期不明可清空。</small></label>
      <label className="form-field"><span>关联开放日</span><select aria-label="关联开放日" value={selected} disabled={!path || state.loading || Boolean(state.error)} onChange={event => setSelection({ value: event.target.value, version: state.data?.settings_version_id, validate: true })}>
        <option value="">{state.loading ? "正在查找开放日…" : "暂不关联"}</option>
        {selected && !choices.some(item => item.date === selected) && <option value={selected}>{selected} · 已存档</option>}
        {choices.map(item => <option key={item.date} value={item.date}>{openingDateLabel(item)}</option>)}
      </select><small>{editing && !validate ? "保留已存档日期；修改申请日期后可重新选择。" : "默认选择申请当日或之后最近的开放日，可改选后续日期。"}</small></label>
    </div>
    <input type="hidden" name="open_date" value={selected} />
    <input type="hidden" name="validate_opening_date" value={String(validate)} />
    <input type="hidden" name="opening_settings_version_id" value={version || ""} />
    {state.error && <p className="error-note" role="alert">{state.error}</p>}
    {!state.loading && state.data?.notices.map(note => <p className="opening-notice" key={note}>{note}</p>)}
    <div className="opening-section-footer"><span>开放日关联仅用于存档，确认日期与份额仍按实际材料填写。</span><Button type="button" variant="ghost" disabled={!path || state.loading} onClick={() => { setSelection({}); setRefresh(value => value + 1); }}>刷新开放日</Button></div>
  </section>;
}
