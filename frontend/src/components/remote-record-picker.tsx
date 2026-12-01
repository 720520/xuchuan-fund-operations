import { useState } from "react";
import { useDebouncedValue, useQueryResource, type RecordPage } from "../query-resource";
import { Button } from "./ui/button";
import { ErrorNote } from "./workspace-primitives";

/** Search results are temporary; the selected record belongs to the user's form. */
export function RemoteRecordPicker<T extends { id: string }>({ path, name, label, format, revision, disabled, initialRecord, onSelect, required = true }: {
  path: string; name?: string; label: string; format: (record: T) => string; revision: number;
  disabled?: boolean; initialRecord?: T; onSelect?: (record: T) => void; required?: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const [chosen, setChosen] = useState<T>();
  const selected = onSelect ? initialRecord : chosen || initialRecord;
  const query = useDebouncedValue(search.trim());
  const params = new URLSearchParams({ paginated: "true", q: query, limit: "50", offset: String(page * 50) });
  if (/\/documents(?:\?|$)/.test(path) && !path.includes("file_kind=")) params.set("file_kind", "files");
  const state = useQueryResource<RecordPage<T>>(expanded ? `${path}${path.includes("?") ? "&" : "?"}${params}` : null, revision);
  const searching = search.trim() !== query;
  return <div className="remote-record-picker">
    {name && <select name={name} required={required} aria-label={label} value={selected?.id || ""} onChange={() => undefined} disabled={disabled}>
      <option value="">请选择{label}</option>
      {selected && <option value={selected.id}>{format(selected)}</option>}
    </select>}
    {!name && <p>{selected ? format(selected) : `尚未选择${label}`}</p>}
    <Button type="button" variant="outline" disabled={disabled} onClick={() => setExpanded(value => !value)}>{expanded ? "收起搜索" : `搜索${label}`}</Button>
    {expanded && <div>
      <input aria-label={`搜索${label}`} placeholder="输入名称或编号" value={search} maxLength={200} disabled={disabled} onChange={event => { setSearch(event.target.value); setPage(0); }} />
      <ErrorNote error={state.error} />
      {state.loading || searching ? <p role="status">正在搜索…</p> : <>
        <div className="compact-list">{state.data?.items.map(record => <Button type="button" key={record.id} variant="ghost" disabled={disabled} aria-pressed={selected?.id === record.id} onClick={() => { setChosen(record); onSelect?.(record); setExpanded(false); }}>{format(record)}</Button>)}</div>
        {!state.data?.items.length && !state.error && <p>未找到匹配记录，可更换搜索词。</p>}
      </>}
      <div className="row-actions">
        <Button type="button" variant="ghost" disabled={disabled || state.loading || searching || !page} onClick={() => setPage(value => value - 1)}>上一页</Button>
        <span>第 {page + 1} 页 · 共 {state.data?.total ?? "—"} 条</span>
        <Button type="button" variant="ghost" disabled={disabled || state.loading || searching || !state.data || (page + 1) * 50 >= state.data.total} onClick={() => setPage(value => value + 1)}>下一页</Button>
      </div>
    </div>}
  </div>;
}
