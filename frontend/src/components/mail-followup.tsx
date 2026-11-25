import { useState } from "react";
import { post, useResource, type DocPage, type Investor, type MailItem, type Product } from "../api";
import { ActionForm, Field, val } from "../forms";
import { ErrorNote } from "./workspace-primitives";
import { Button } from "./ui/button";
import { MailDetailView } from "./mail-detail-view";
import { MaterialReview } from "./material-review";
import { EvidencePreview } from "./evidence-preview";

export function MailFollowup({ managerId, mailItemId, revision, products, investors, canWrite, canManageInvestors, canDownload, onSaved, onOpenMail }: {
  managerId: string; mailItemId: string; revision: number; products: Product[]; investors: Investor[];
  canWrite: boolean; canManageInvestors: boolean; canDownload: boolean; onSaved: () => void; onOpenMail: () => void;
}) {
  const [page, setPage] = useState(0);
  const [selected, setSelected] = useState("");
  const [notice, setNotice] = useState("");
  const mailState = useResource<{ items: MailItem[] }>(`/managers/${managerId}/mail-items?paginated=true&item_id=${encodeURIComponent(mailItemId)}`, revision);
  const docsState = useResource<DocPage>(`/managers/${managerId}/documents?paginated=true&file_kind=files&limit=50&offset=${page * 50}&mail_item_id=${encodeURIComponent(mailItemId)}`, revision);
  const mail = mailState.data?.items[0];
  const documents = docsState.data?.items || [];
  const document = documents.find(value => value.id === selected) || documents.find(value => value.filename.toLowerCase().endsWith(".pdf")) || documents[0];
  return <div className="mail-followup-review">
    <ErrorNote error={[mailState.error, docsState.error].filter(Boolean).join("；")} />
    {notice && <p role="status" className="inline-note">{notice}</p>}
    {mail ? <>
      <h3>{mail.action?.suggested_action || mail.title}</h3>
      <p className="muted">{mail.title}</p>
      <section aria-label="跟进相关资料">
        <h3>相关资料 · {docsState.data?.total ?? "—"} 份</h3>
        {documents.length > 0 && <>
          <label>选择资料<select aria-label="选择跟进资料" value={document?.id || ""} onChange={event => setSelected(event.target.value)}>{documents.map(value => <option key={value.id} value={value.id}>{value.filename} · {value.investors?.map(investor => investor.display_name).join("、") || "投资者归属待补充"}</option>)}</select></label>
          {document && (canWrite && (document.sensitivity !== "investor_sensitive" || canManageInvestors)
            ? <MaterialReview key={`${document.id}:${document.material_revision}`} document={document} products={products} investors={investors} canDownload={canDownload} done={() => { setNotice("资料归属与核验状态已保存，跟进事项继续保留。"); onSaved(); }} />
            : <EvidencePreview documents={document ? [document] : []} canDownload={canDownload} />)}
        </>}
        {!documents.length && <p>{docsState.loading ? "正在读取相关资料…" : "当前无可查看的归档资料，可展开下方来源邮件核对。"}</p>}
        {(docsState.data?.total || 0) > 50 && <div className="row-actions"><Button variant="ghost" disabled={!page || docsState.loading} onClick={() => setPage(page - 1)}>上一页资料</Button><span>第 {page + 1} 页</span><Button variant="ghost" disabled={docsState.loading || (page + 1) * 50 >= (docsState.data?.total || 0)} onClick={() => setPage(page + 1)}>下一页资料</Button></div>}
      </section>
      <details><summary>查看来源邮件正文与附件</summary><MailDetailView item={mail} canDownload={canDownload} /></details>
      <Button variant="ghost" onClick={onOpenMail}>到邮件中心查看</Button>
      {canWrite && mail.action?.status === "open" && <ActionForm label="记录跟进完成" done={onSaved} submit={form => post(`/mail-actions/${mail.action!.id}/complete`, { revision: mail.action!.revision, reason: val(form, "reason") }).then(() => setNotice("跟进已完成，处理记录已保存。"))}>
        <p className="inline-note">核对完成后再办结此项跟进。资料归属和版本核验状态需分别保存。</p>
        <Field label="处理说明（选填）"><textarea name="reason" maxLength={2000} rows={3} /></Field>
      </ActionForm>}
      {mail.action?.status !== "open" && <p className="inline-note">此项跟进已结束。</p>}
    </> : <p>{mailState.loading ? "正在读取跟进事项…" : "跟进邮件不可访问或已不存在。"}</p>}
  </div>;
}
