import { useEffect, useState, type ReactNode } from "react";
import { Mail, Paperclip } from "lucide-react";
import { post, put, useResource, mailCategoryLabel, timestamp, type MailItem, type Mailbox } from "./api";
import { Button } from "./components/ui/button";

import { mailCategories, mailClassificationPayload } from "./mail-actions";

type MailPage = { items: MailItem[]; total: number; offset: number; limit: number };
function dispositionLabel(source: string) {
  return ({
    manual_notification: "仅作通知",
    manual_duplicate: "重复邮件",
    manual_void: "误发 / 作废",
  } as Record<string, string>)[source];
}
export function MailWorkspace({ base, boxes, boxesError, revision, canWrite, canManageShares, target, renderDetail, onAction, onClassify: _onClassify, onShareEvent, onPositionSnapshot, onChanged }: {
  base: string; boxes: Mailbox[]; boxesError?: string; revision: number; canWrite: boolean; canManageShares: boolean;
  target?: { itemId: string; request: number } | null;
  renderDetail: (item: MailItem) => ReactNode;
  onChanged: () => void;
  onAction: (item: MailItem) => void; onClassify: (item: MailItem) => void; onShareEvent: (item: MailItem) => void; onPositionSnapshot: (item: MailItem) => void;
}) {
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [localRevision, setLocalRevision] = useState(0);
  const [followup, setFollowup] = useState(false);
  const [mailbox, setMailbox] = useState("");
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState("");
  const [targetItem, setTargetItem] = useState("");
  useEffect(() => {
    if (!target?.itemId) return;
    setMailbox("");
    setFilter("all");
    setSearch("");
    setOffset(0);
    setSelected(target.itemId);
    setTargetItem(target.itemId);
  }, [target?.itemId, target?.request]);
  const params = new URLSearchParams({ paginated: "true", limit: "50", offset: String(offset), view: filter, q: search });
  if (mailbox) params.set("mailbox_id", mailbox);
  if (targetItem) params.set("item_id", targetItem);
  const state = useResource<MailPage>(`${base}/mail-items?${params}`, revision + localRevision);
  const items = state.data?.items || [];
  const item = items.find((entry) => entry.id === selected) || items[0];
  const currentBox = boxes.find((box) => box.id === mailbox);
  useEffect(() => { setSelectedIds(new Set()); setFeedback(""); }, [base, mailbox, filter, search, offset]);
  useEffect(() => { setFollowup(false); }, [item?.id]);
  const selectedItems = items.filter(entry => selectedIds.has(entry.id));
  async function applyToMail(targets: MailItem[], category?: string) {
    if (busy || state.loading || !targets.length) return;
    setBusy(true); setFeedback("");
    let failed = targets.map(entry => entry.id);
    try {
      if (category) {
        const failures: string[] = [];
        let firstError = "";
        for (const entry of targets) {
          try { await put(`/mail-items/${entry.id}/classification`, mailClassificationPayload(entry, category)); }
          catch (error) { failures.push(entry.id); firstError ||= (error as Error).message; }
        }
        failed = failures;
        setFeedback(`已更新 ${targets.length - failures.length} 封${failures.length ? `；${failures.length} 封未保存：${firstError}` : "。"}`);
      } else {
        await post(`${base}/mail-items/archive`, { items: targets.map(entry => ({ item_id: entry.id, revision: entry.revision })) });
        failed = [];
        setFeedback(`已归档 ${targets.length} 封，原文和附件仍可查找。`);
      }
    } catch (error) { setFeedback((error as Error).message); }
    finally {
      setSelectedIds(new Set(failed)); setBusy(false);
      setLocalRevision(value => value + 1); onChanged();
    }
  }
  async function addFollowup(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!item || busy) return;
    const text = String(new FormData(event.currentTarget).get("followup") || "").trim();
    if (!text) return;
    setBusy(true);
    try {
      await put(`/mail-items/${item.id}/classification`, { revision: item.revision, category: item.category in mailCategories ? item.category : "other", handling_mode: "task", suggested_action: text });
      setFollowup(false); setFeedback("已添加跟进。"); setLocalRevision(value => value + 1); onChanged();
    } catch (error) { setFeedback((error as Error).message); }
    finally { setBusy(false); }
  }
  function chooseMailbox(id: string) { setTargetItem(""); setMailbox(id); setOffset(0); setSelected(""); setFilter("all"); setSearch(""); }
  return <section className="mail-workspace">
    <aside className="mail-account-nav" aria-label="选择接收邮箱">
      <h2>邮箱</h2>
      {boxesError && <p role="alert">{boxesError}</p>}
      <button className={!mailbox ? "current" : ""} aria-pressed={!mailbox} onClick={() => chooseMailbox("")}><Mail size={16} /><span><strong>全部邮箱</strong><small>全部已接收邮件</small></span></button>
      {boxes.map((box) => <button key={box.id} className={mailbox === box.id ? "current" : ""} aria-pressed={mailbox === box.id} onClick={() => chooseMailbox(box.id)}>
        <Mail size={16} /><span><strong>{box.label}</strong><small>{box.username || "已登记邮箱"}</small><small>{box.error ? "同步异常" : box.enabled ? "已启用" : "已停用"}</small></span>
      </button>)}
      {!boxes.length && !boxesError && <p>尚未接入邮箱，请在组织与权限中配置。</p>}
      <p className="mail-readonly-note">只读接收 · 原件留存</p>
    </aside>
    <section className="mail-message-list" aria-label="邮件列表">
      <header><h2>{currentBox?.label || "全部邮箱"}</h2><small>{state.data ? `${state.data.total} 封邮件` : "正在加载…"}</small>
        <input aria-label="搜索邮件" placeholder="搜索主题、附件、发件人或产品" value={search} onChange={(e) => { setTargetItem(""); setSearch(e.target.value); setOffset(0); setSelected(""); }} />
        <select aria-label="邮件处理状态" value={filter} onChange={(e) => { setTargetItem(""); setFilter(e.target.value); setOffset(0); setSelected(""); }}>
          <option value="all">全部邮件</option><option value="attention">需要处理</option><option value="archived">已归档</option><option value="pending">待分类</option>
        </select>
      </header>
      {canWrite && <div className="mail-batch-actions">
        <label><input type="checkbox" aria-label="选择当前页邮件" disabled={busy || state.loading || !items.length} checked={items.length > 0 && selectedItems.length === items.length} onChange={e => setSelectedIds(new Set(e.target.checked ? items.map(entry => entry.id) : []))} />本页</label>
        <span>已选 {selectedItems.length}</span>
        <select aria-label="批量分类" value="" disabled={!selectedItems.length || busy || state.loading} onChange={e => void applyToMail(selectedItems, e.target.value)}><option value="">修改分类</option>{Object.entries(mailCategories).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
        <Button variant="outline" disabled={!selectedItems.length || busy || state.loading} onClick={() => void applyToMail(selectedItems)}>归档</Button>
      </div>}
      {state.error && <p className="mail-list-note" role="alert">{state.error}</p>}
      <div className="mail-message-rows">
        {items.map((entry) => <div key={entry.id} className="mail-selectable-row">{canWrite && <input type="checkbox" aria-label={`选择邮件 ${entry.title}`} disabled={busy || state.loading} checked={selectedIds.has(entry.id)} onChange={e => setSelectedIds(current => { const next = new Set(current); if (e.target.checked) next.add(entry.id); else next.delete(entry.id); return next; })} />}<button key={entry.id} className={`mail-message-row ${entry.id === item?.id ? "current" : ""}`} aria-pressed={entry.id === item?.id} onClick={() => setSelected(entry.id)}>
          <span className="mail-row-sender">{entry.sender || "发件人未提供"}</span>
          <strong>{entry.title || "（无主题）"}</strong>
          <span className="mail-row-excerpt">{entry.excerpt || "暂无正文摘要"}</span>
          <span className="mail-row-foot"><time>{timestamp(entry.created_at)}</time>{entry.attachment_count > 0 && <span><Paperclip size={12} />{entry.attachment_count}</span>}{entry.receipt_count > 1 && <span>接收 {entry.receipt_count} 次</span>}</span>
          <small>{mailCategoryLabel(entry.category)}{entry.status === "completed" ? " · 已归档" : ""}{dispositionLabel(entry.classification_source) ? ` · ${dispositionLabel(entry.classification_source)}` : entry.action?.status === "open" ? " · 待处理" : ""}</small>
        </button></div>)}
        {!items.length && !state.error && <p className="mail-list-note">{state.loading ? "正在读取邮件…" : "当前范围暂无邮件"}</p>}
      </div>
      <footer className="mail-list-pagination">
        <Button variant="ghost" disabled={offset === 0 || state.loading} onClick={() => { setTargetItem(""); setOffset(Math.max(0, offset - 50)); setSelected(""); }}>上一页</Button>
        <span>{Math.floor(offset / 50) + 1} / {Math.max(1, Math.ceil((state.data?.total || 0) / 50))}</span>
        <Button variant="ghost" disabled={state.loading || !state.data || offset + 50 >= state.data.total} onClick={() => { setTargetItem(""); setOffset(offset + 50); setSelected(""); }}>下一页</Button>
      </footer>
    </section>
    <article className="mail-reading-pane" aria-label="邮件正文与附件">
      {currentBox && <div className="mail-current-source">{currentBox.label} · 最近同步 {timestamp(currentBox.last_sync)}{currentBox.error && <p role="alert">{currentBox.error}</p>}</div>}
      {feedback && <p className="inline-note" role="status">{feedback}</p>}
      {item ? <>
        {canWrite && <div className="mail-quick-actions">
          <label>类别 <select aria-label="修改邮件分类" value={item.category in mailCategories ? item.category : ""} disabled={busy || state.loading} onChange={e => void applyToMail([item], e.target.value)}><option value="" disabled>待分类</option>{Object.entries(mailCategories).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <Button variant="outline" disabled={busy || state.loading || item.status === "completed"} onClick={() => void applyToMail([item])}>{item.status === "completed" ? "已归档" : "归档"}</Button>
          <Button variant="ghost" disabled={busy || state.loading} onClick={() => setFollowup(value => !value)}>添加跟进</Button>
        </div>}
        {followup && <form className="mail-followup-form" onSubmit={event => void addFollowup(event)}><input name="followup" aria-label="跟进内容" required maxLength={500} placeholder="例如：联系托管补发确认书" autoFocus /><Button type="submit" disabled={busy || state.loading}>保存跟进</Button></form>}

        {((canWrite && (item.action?.status === "open" || item.status === "pending")) || (canManageShares && item.category === "investor_redemption" && item.action?.status === "open")) && <div className="mail-reading-actions">
          {canWrite && item.action?.status === "open" && <><span>{item.action.suggested_action}</span><Button variant="outline" onClick={() => onAction(item)}>处理待办</Button></>}
          {canManageShares && item.category === "investor_redemption" && item.action?.status === "open" && <Button onClick={() => onShareEvent(item)}>整理份额信息</Button>}
          {canManageShares && item.category === "investor_redemption" && item.action?.status === "open" && <Button variant="ghost" onClick={() => onPositionSnapshot(item)}>登记持仓快照</Button>}
        </div>}
        {renderDetail(item)}
      </> : <p className="mail-list-note">{state.loading ? "正在读取…" : "选择邮件后在此阅读正文和附件"}</p>}
    </article>
  </section>;
}
