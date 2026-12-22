import { useEffect, useState } from "react";
import { CheckCheck, ExternalLink, FileSearch, Link2Off, RefreshCw } from "lucide-react";

import {
  api,
  ApiError,
  post,
  put,
  timestamp,
  type BusinessMatter,
  type MailAttachmentRoute,
} from "../api";
import {
  buildMailRouteConfirmItems,
  mailRouteCategoryLabels,
  mailRouteDecisionLabels,
  mailRouteStatusLabels,
} from "../mail-routing";
import { Button } from "./ui/button";
import { ErrorNote, Status } from "./workspace-primitives";
import { RemoteRecordPicker } from "./remote-record-picker";
import { useDebouncedValue, useQueryResource } from "../query-resource";

type RoutePage = { items: MailAttachmentRoute[]; count: number; total: number; offset: number; limit: number };
type MatterChoice = Pick<BusinessMatter, "id" | "revision" | "business_type" | "product_name" | "investor_name" | "external_business_ref">;
const matterLabel = (matter: MatterChoice) => `${typeLabels[matter.business_type]} · ${matter.product_name} · ${matter.investor_name} · ${matter.external_business_ref || "无外部编号"}`;
const typeLabels = { subscription: "认购", purchase: "申购", redemption: "赎回" };
const confidenceLabels = { high: "高", medium: "中", low: "低" };

export function MailRoutingPanel({
  base,
  revision,
  canWrite,
  onChanged,
  onOpenMail,
}: {
  base: string;
  revision: number;
  canWrite: boolean;
  onChanged: () => void;
  onOpenMail: (mailItemId: string) => void;
}) {
  const [opened, setOpened] = useState(false);
  const [localRevision, setLocalRevision] = useState(0);
  const [status, setStatus] = useState("pending");
  const [category, setCategory] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const query = useDebouncedValue(search.trim());
  const [matterCache, setMatterCache] = useState<Record<string, MatterChoice>>({});
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [matterByRoute, setMatterByRoute] = useState<Record<string, string>>({});
  const [saveRule, setSaveRule] = useState(false);
  const [confirmReason, setConfirmReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const params = new URLSearchParams({ paginated: "true", status, limit: "200", offset: String(page * 200), q: query });
  if (category) params.set("category", category);
  const state = useQueryResource<RoutePage>(opened ? `${base}/mail-attachment-routes?${params}` : null, revision + localRevision);
  const searching = query !== search.trim();
  const routes = searching ? [] : state.data?.items || [];
  const selectableRoutes = routes.filter((route) => route.status === "pending" || route.status === "suggested");
  const selectedRouteIds = new Set(selectableRoutes.filter((route) => selected.has(route.id)).map((route) => route.id));
  const allSelected = selectableRoutes.length > 0 && selectedRouteIds.size === selectableRoutes.length;

  useEffect(() => {
    setSelected(new Set());
  }, [base, status, category, search, page]);

  useEffect(() => {
    if (state.data && page > 0 && page * 200 >= state.data.total) setPage(Math.max(0, Math.ceil(state.data.total / 200) - 1));
  }, [state.data, page]);

  // Preserve chosen IDs, but refresh their revisions after a conflict or an
  // explicit refresh. A cached search result must not trap the user in 409s.
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    const ids = [...new Set(Object.values(matterByRoute))].filter(Boolean);
    void Promise.all(ids.map(async id => {
      try {
        const matter = await api<BusinessMatter>(`/business-matters/${id}`, { signal: controller.signal });
        if (active) setMatterCache(current => ({ ...current, [id]: matter }));
      } catch (error) {
        if (!active) return;
        if (error instanceof ApiError && [403, 404].includes(error.status)) {
          setMatterCache(current => { const next = { ...current }; delete next[id]; return next; });
        }
        setMessage(error instanceof Error ? error.message : "已选业务更新失败，请重新搜索选择。");
      }
    }));
    return () => { active = false; controller.abort(); };
  }, [base, localRevision]);

  function refresh(success?: string) {
    if (success) setMessage(success);
    setSelected(new Set());
    setLocalRevision((value) => value + 1);
    onChanged();
  }

  async function batchConfirm() {
    if (!selectedRouteIds.size || busy || (state.loading || searching)) return;
    setBusy(true);
    setMessage("");
    try {
      const items = buildMailRouteConfirmItems(routes, selectedRouteIds, matterByRoute, Object.values(matterCache));
      await post("/mail-attachment-routes/confirm-batch", {
        items,
        reason: confirmReason.trim(),
        save_rule: saveRule,
      });
      refresh(`已确认 ${items.length} 个附件；业务状态未自动推进。`);
      setConfirmReason("");
    } catch (caught) {
      setMessage((caught as Error).message);
      if (caught instanceof ApiError && caught.status === 409) setLocalRevision(value => value + 1);
    } finally {
      setBusy(false);
    }
  }

  async function correctCategory(route: MailAttachmentRoute, next: MailAttachmentRoute["category"]) {
    if (next === route.category) return;
    setBusy(true);
    try {
      await put(`/mail-attachment-routes/${route.id}/classification`, {
        revision: route.revision,
        category: next,
        reason: "",
      });
      refresh("附件分类已修正，变更已留痕。");
    } catch (caught) {
      setMessage((caught as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function batchDismiss() {
    if (!selectedRouteIds.size || busy || (state.loading || searching)) return;
    setBusy(true);
    setMessage("");
    try {
      const items = selectableRoutes.filter((route) => selectedRouteIds.has(route.id)).map((route) => ({
        route_id: route.id, route_revision: route.revision,
      }));
      await post("/mail-attachment-routes/dismiss-batch", { items, reason: confirmReason.trim() });
      refresh(`已将 ${items.length} 个附件标记为已整理（无需关联）；可在已整理筛选中查看或恢复。`);
      setConfirmReason("");
    } catch (caught) {
      setMessage((caught as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function reopen(route: MailAttachmentRoute) {
    setBusy(true);
    setMessage("");
    try {
      await post(`/mail-attachment-routes/${route.id}/reopen`, { revision: route.revision, reason: "" });
      refresh("已恢复待整理，之前的处理记录仍保留。");
    } catch (caught) {
      setMessage((caught as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function unlink(route: MailAttachmentRoute) {
    if (!route.confirmed_matter_revision) return;
    const reason = window.prompt("请说明解除错误关联的原因");
    if (!reason?.trim()) return;
    setBusy(true);
    try {
      await post(`/mail-attachment-routes/${route.id}/unlink`, {
        revision: route.revision,
        matter_revision: route.confirmed_matter_revision,
        reason: reason.trim(),
      });
      refresh("错误关联已解除；原决定仍保留在历史中。");
    } catch (caught) {
      setMessage((caught as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function toggle(routeId: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(routeId)) next.delete(routeId);
      else next.add(routeId);
      return next;
    });
  }

  return <details className="mail-routing-panel" onToggle={event => { if (event.currentTarget.open) setOpened(true); }}>
    <summary>
      <span><strong>附件关联与整理</strong><small>仅在需要关联业务事项或单独整理附件时展开</small></span>
      {opened && <span>{state.data?.total ?? "…"} 份</span>}
    </summary>
    <div className="mail-routing-toolbar">
      <select aria-label="附件分流状态" value={status} disabled={busy} onChange={(event) => { setStatus(event.target.value); setPage(0); }}>
        <option value="pending">待整理</option><option value="suggested">有候选</option>
        <option value="confirmed">已确认</option><option value="dismissed">已整理（无需关联）</option><option value="all">全部</option>
      </select>
      <select aria-label="附件分类" value={category} disabled={busy} onChange={(event) => { setCategory(event.target.value); setPage(0); }}>
        <option value="">全部分类</option>
        {Object.entries(mailRouteCategoryLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select>
      <input aria-label="搜索附件分流" placeholder="搜索附件或邮件主题" value={search} maxLength={200} disabled={busy} onChange={(event) => { setSearch(event.target.value); setPage(0); }} />
      {canWrite && <Button
        variant="outline"
        disabled={busy || (state.loading || searching) || !selectableRoutes.length}
        aria-pressed={allSelected}
        onClick={() => setSelected(new Set(allSelected ? [] : selectableRoutes.map((route) => route.id)))}
      >{allSelected ? "取消本页全选" : "全选本页"}</Button>}
      {canWrite && <input aria-label="批量处理备注" placeholder="备注（选填）" value={confirmReason} onChange={(event) => setConfirmReason(event.target.value)} />}
      {canWrite && <label className="mail-route-rule"><input type="checkbox" checked={saveRule} onChange={(event) => setSaveRule(event.target.checked)} />保存简单规则</label>}
      {canWrite && <Button disabled={!selectedRouteIds.size || busy || (state.loading || searching)} onClick={() => void batchConfirm()}><CheckCheck />确认所选 {selectedRouteIds.size || ""}</Button>}
      {canWrite && <Button variant="outline" disabled={!selectedRouteIds.size || busy || (state.loading || searching)} onClick={() => void batchDismiss()}>无需关联，标记已整理</Button>}
      <Button variant="ghost" disabled={busy} onClick={() => setLocalRevision((value) => value + 1)}><RefreshCw />刷新</Button>
    </div>
    {canWrite && <p className="mail-list-note">已选 {selectedRouteIds.size} 份；全选仅包含当前列表的待整理或有候选附件，最多 200 份。无需关联可直接标记已整理；此操作不代表解析成功、合同核验或业务完成。</p>}
    <ErrorNote error={state.error || message} />
    <div className="mail-routing-list">
      {routes.map((route) => {
        const selectedMatterId = matterByRoute[route.id] ?? route.confirmed_business_matter_id ?? route.candidates[0]?.business_matter_id ?? "";
        const candidate = route.candidates.find(value => value.business_matter_id === selectedMatterId);
        const selectedMatter: MatterChoice | undefined = matterCache[selectedMatterId] || (candidate ? {
          id: candidate.business_matter_id, revision: candidate.matter_revision,
          business_type: candidate.business_type, product_name: candidate.product_name,
          investor_name: candidate.investor_name, external_business_ref: candidate.external_business_ref,
        } : undefined);
        const canSelect = route.status === "pending" || route.status === "suggested";
        return <article key={route.id} className={selected.has(route.id) ? "selected" : ""}>
          <header>
            {canWrite && canSelect && <input aria-label={`选择附件 ${route.filename}`} type="checkbox" checked={selected.has(route.id)} disabled={busy || (state.loading || searching)} onChange={() => toggle(route.id)} />}
            <div><strong>{route.filename}</strong><span>{route.mail_subject}</span></div>
            <Status state={route.status} text={mailRouteStatusLabels[route.status]} />
          </header>
          <div className="mail-route-meta">
            <span>{route.category_label}</span><span>置信度 {confidenceLabels[route.confidence_level]}</span>
            <span>{timestamp(route.mail_created_at)}</span>
            {route.duplicate_of_document_id && <em>内容重复，已提示复用</em>}
          </div>
          <div className="mail-route-candidates">
            <RemoteRecordPicker<MatterChoice>
              path={`${base}/business-matters`}
              label={`附件 ${route.filename} 的业务事项`}
              revision={revision + localRevision}
              initialRecord={selectedMatter}
              disabled={!canWrite || !canSelect || busy || state.loading}
              format={matterLabel}
              onSelect={matter => {
                setMatterCache(current => ({ ...current, [matter.id]: matter }));
                setMatterByRoute(current => ({ ...current, [route.id]: matter.id }));
              }}
            />
            {route.candidates.map((candidate) => <small key={candidate.id}>
              候选 {candidate.score} 分：{candidate.reasons.map((reason) => reason.message).join("、")}
            </small>)}
            {!route.candidates.length && <small>{route.status === "dismissed" ? "已记录无需关联业务事项" : "没有可靠候选；需要关联时请选择业务事项，无需关联可标记已整理"}</small>}
          </div>
          <footer>
            <Button variant="ghost" onClick={() => onOpenMail(route.mail_item_id)}><ExternalLink />查看原邮件</Button>
            <Button variant="ghost" onClick={() => window.open(`/api/documents/${route.document_id}/preview`, "_blank", "noopener,noreferrer")}><FileSearch />查看附件</Button>
            {canWrite && canSelect && <select aria-label={`修改附件 ${route.filename} 分类`} value={route.category} disabled={busy || (state.loading || searching)} onChange={event => void correctCategory(route, event.target.value as MailAttachmentRoute["category"])}>{Object.entries(mailRouteCategoryLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>}
            {canWrite && route.status === "dismissed" && <Button variant="ghost" disabled={busy} onClick={() => void reopen(route)}>恢复待整理</Button>}
            {canWrite && route.status === "confirmed" && <Button variant="ghost" disabled={busy} onClick={() => void unlink(route)}><Link2Off />解除关联</Button>}
          </footer>
          {route.decisions.length > 0 && <details className="mail-route-history"><summary>人工决定 {route.decisions.length} 条</summary>{route.decisions.map((decision) => <p key={decision.id}><time>{timestamp(decision.created_at)}</time> · {mailRouteDecisionLabels[decision.decision] || decision.decision}{decision.reason ? ` · ${decision.reason}` : ""}</p>)}</details>}
        </article>;
      })}
      {!routes.length && !(state.loading || searching) && <p className="mail-list-note">当前筛选范围没有附件。</p>}
    </div>
    <div className="row-actions">
      <Button variant="ghost" disabled={busy || state.loading || searching || !page} onClick={() => setPage(value => value - 1)}>上一页附件</Button>
      <span>第 {page + 1} 页 · 共 {Math.max(1, Math.ceil((state.data?.total || 0) / 200))} 页 · 共 {state.data?.total ?? "—"} 份</span>
      <Button variant="ghost" disabled={busy || state.loading || searching || !state.data || (page + 1) * 200 >= state.data.total} onClick={() => setPage(value => value + 1)}>下一页附件</Button>
    </div>
  </details>;
}
