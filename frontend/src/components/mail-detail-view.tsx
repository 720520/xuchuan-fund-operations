import { useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Download, FileText, Mail } from "lucide-react";

import {
  mailCategoryLabel,
  timestamp,
  useResource,
  type MailDetail,
  type MailItem,
} from "../api";
import { ErrorNote } from "./workspace-primitives";

function scrollableMailHtml(source: string) {
  if (source.includes('id="xuchuan-mail-scroll"')) return source;
  const viewerStyle =
    "<style>html,body{width:100%!important;height:100%!important;overflow:hidden!important}" +
    "#xuchuan-mail-scroll{box-sizing:border-box;width:100%;height:100vh;max-width:none!important;" +
    "margin:0!important;padding:24px;overflow:auto!important;scrollbar-gutter:stable}" +
    "#xuchuan-mail-scroll::-webkit-scrollbar{width:12px;height:12px}" +
    "#xuchuan-mail-scroll::-webkit-scrollbar-thumb{background:#a8aa9f;border-radius:8px}</style>";
  const withStyle = source.replace(/<\/head>/i, `${viewerStyle}</head>`);
  return withStyle
    .replace(/<body([^>]*)>/i, '<body$1><div id="xuchuan-mail-scroll">')
    .replace(/<\/body>/i, "</div></body>");
}

export function MailDetailView({ item, canDownload }: { item: MailItem; canDownload: boolean }) {
  const state = useResource<MailDetail>(`/mail-items/${item.id}`, item.revision);
  const [bodyMode, setBodyMode] = useState<"html" | "text">("html");
  const bodyFrame = useRef<HTMLIFrameElement>(null);
  function scrollHtmlBody(distance: number) {
    const frame = bodyFrame.current;
    const scrollArea = frame?.contentDocument?.getElementById("xuchuan-mail-scroll");
    if (scrollArea) scrollArea.scrollBy({ left: distance, behavior: "smooth" });
  }
  if (state.loading && !state.data) return <p className="loading-copy">正在读取邮件原件…</p>;
  if (state.error) return <ErrorNote error={state.error} />;
  const detail = state.data;
  if (!detail) return null;
  return (
    <div className="mail-detail">
      <header className="mail-detail-message-head">
        <span aria-hidden="true"><Mail size={18} /></span>
        <div>
          <h3>{detail.subject}</h3>
          <p>{detail.sender || "发件人未提供"}</p>
        </div>
      </header>
      <dl className="mail-detail-meta">
        <div><dt>发件人</dt><dd>{detail.sender || "未提供"}</dd></div>
        <div><dt>收件人</dt><dd>{detail.to || "未提供"}</dd></div>
        {detail.cc && <div><dt>抄送</dt><dd>{detail.cc}</dd></div>}
        <div><dt>邮件时间</dt><dd>{detail.sent_at || "未提供"}</dd></div>
        <div><dt>系统收到</dt><dd>{timestamp(detail.received_at)}</dd></div>
        <div>
          <dt>来源</dt>
          <dd>{detail.sources.map((source) => `${source.mailbox} / ${source.folder}`).join("；") || "来源待补"}</dd>
        </div>
        <div><dt>分类</dt><dd>{mailCategoryLabel(detail.category)}</dd></div>
      </dl>
      <section className="mail-detail-section">
        <div className="mail-detail-heading">
          <h3>正文</h3>
          <div className="mail-detail-tools">
            {detail.body_html && (
              <>
                {bodyMode === "html" && (
                  <div className="mail-horizontal-controls" aria-label="横向移动正文">
                    <button type="button" onClick={() => scrollHtmlBody(-360)}><ChevronLeft size={14} />左移</button>
                    <button type="button" onClick={() => scrollHtmlBody(360)}>右移<ChevronRight size={14} /></button>
                  </div>
                )}
                <div className="mail-body-switch" aria-label="正文显示方式">
                  <button type="button" aria-pressed={bodyMode === "html"} className={bodyMode === "html" ? "active" : ""} onClick={() => setBodyMode("html")}>原始排版</button>
                  <button type="button" aria-pressed={bodyMode === "text"} className={bodyMode === "text" ? "active" : ""} onClick={() => setBodyMode("text")}>纯文本</button>
                </div>
              </>
            )}
            {canDownload && <a className="text-link" href={`/api/documents/${detail.document_id}/download`}>下载邮件原件</a>}
          </div>
        </div>
        {detail.body_html && bodyMode === "html" ? (
          <iframe
            ref={bodyFrame}
            className="mail-detail-html"
            title={`邮件正文：${detail.subject}`}
            sandbox="allow-same-origin"
            scrolling="yes"
            referrerPolicy="no-referrer"
            srcDoc={scrollableMailHtml(detail.body_html)}
          />
        ) : (
          <pre className="mail-detail-body">{detail.body || "（邮件没有可显示的文本正文，请查看附件或下载原件。）"}</pre>
        )}
      </section>
      <section className="mail-detail-section">
        <div className="mail-detail-heading">
          <h3>附件</h3>
          <span>{detail.attachments.length} 个</span>
        </div>
        {detail.attachments.length ? (
          <div className="mail-attachment-list">
            {detail.attachments.map((attachment) => (
              <article key={attachment.id}>
                <FileText size={17} />
                <div>
                  <strong>{attachment.filename}</strong>
                  <small>{attachment.media_type} · {(attachment.size / 1024).toFixed(1)} KB</small>
                </div>
                {canDownload ? (
                  <a className="icon-link" aria-label={`下载 ${attachment.filename}`} href={`/api/documents/${attachment.id}/download`}>
                    <Download size={15} />
                  </a>
                ) : <small>无下载权限</small>}
              </article>
            ))}
          </div>
        ) : <p className="inline-note">这封邮件没有归档附件。</p>}
      </section>
    </div>
  );
}

