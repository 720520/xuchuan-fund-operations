import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Download, FileText, Mail } from "lucide-react";

import {
  mailCategoryLabel,
  timestamp,
  useResource,
  type MailDetail,
  type MailItem,
} from "../api";
import { ErrorNote } from "./workspace-primitives";
import { MailProductCandidates } from "./mail-product-candidates";

export function MailDetailView({ item, canDownload, canWrite = false, revision = 0, onChanged, onOpenProduct }: {
  item: MailItem; canDownload: boolean; canWrite?: boolean; revision?: number;
  onChanged?: () => void; onOpenProduct?: (id: string) => void;
}) {
  const [externalImages, setExternalImages] = useState(() => {
    try {
      return window.localStorage.getItem("xuchuan.mail.external-images") !== "hidden";
    } catch {
      return true;
    }
  });
  const [fitWidth, setFitWidth] = useState(true);
  const [extractionRefresh, setExtractionRefresh] = useState(0);
  const state = useResource<MailDetail>(`/mail-items/${item.id}${externalImages ? "?external_images=true" : ""}`, item.revision + extractionRefresh);
  const extracting = state.data?.extractions?.some(job => job.status === "queued");
  useEffect(() => {
    if (!extracting) return;
    const timer = window.setInterval(() => setExtractionRefresh(value => value + 1), 4000);
    return () => window.clearInterval(timer);
  }, [extracting]);
  const [bodyMode, setBodyMode] = useState<"html" | "text">("html");
  const bodyFrame = useRef<HTMLIFrameElement>(null);
  function toggleExternalImages() {
    const show = !externalImages;
    setExternalImages(show);
    try {
      window.localStorage.setItem("xuchuan.mail.external-images", show ? "shown" : "hidden");
    } catch { /* Viewing mail still works when browser storage is unavailable. */ }
  }
  useEffect(() => {
    const frame = bodyFrame.current;
    if (!frame || bodyMode !== "html") return;
    const listeners: (() => void)[] = [];
    function resizeBody() {
      const doc = frame?.contentDocument;
      const scroll = doc?.getElementById("xuchuan-mail-scroll");
      const content = doc?.getElementById("xuchuan-mail-content");
      if (!scroll || !content || !doc?.defaultView) return;
      content.classList.toggle("xuchuan-mail-fit", fitWidth);
      content.style.zoom = "1";
      content.style.width = "";
      if (!fitWidth) return;
      const padding = doc.defaultView.getComputedStyle(scroll);
      const available = Math.max(1, scroll.clientWidth - parseFloat(padding.paddingLeft || "0") - parseFloat(padding.paddingRight || "0"));
      const natural = Math.max(content.scrollWidth, content.clientWidth);
      if (natural > available) {
        content.style.width = `${natural}px`;
        content.style.zoom = String(Math.max(0.65, available / natural));
      }
    }
    function loaded() {
      for (const remove of listeners.splice(0)) remove();
      resizeBody();
      for (const img of Array.from(frame!.contentDocument?.images || [])) {
        const failed = () => {
          const label = img.ownerDocument.createElement("span");
          label.className = "xuchuan-image-placeholder";
          label.textContent = `图片加载失败：${img.alt || "邮件图片"}。可查看纯文本或下载原件。`;
          img.replaceWith(label);
          resizeBody();
        };
        img.addEventListener("load", resizeBody);
        img.addEventListener("error", failed);
        listeners.push(() => { img.removeEventListener("load", resizeBody); img.removeEventListener("error", failed); });
        if (img.complete && !img.naturalWidth) failed();
      }
    }
    frame.addEventListener("load", loaded);
    const observer = new ResizeObserver(resizeBody);
    observer.observe(frame);
    loaded();
    return () => { observer.disconnect(); frame.removeEventListener("load", loaded); for (const remove of listeners) remove(); };
  }, [bodyMode, state.data?.body_html, fitWidth]);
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
      <MailProductCandidates key={item.id} mailId={item.id} revision={revision + item.revision} canWrite={canWrite} onChanged={onChanged} onOpenProduct={onOpenProduct} />
      <section className="mail-detail-section">
        <div className="mail-detail-heading">
          <h3>正文</h3>
          <div className="mail-detail-tools">
            {detail.body_html && (
              <>
                {bodyMode === "html" && <>
                  <div className="mail-body-switch" aria-label="正文宽度">
                    <button type="button" aria-pressed={fitWidth} className={fitWidth ? "active" : ""} onClick={() => setFitWidth(true)}>适应宽度</button>
                    <button type="button" aria-pressed={!fitWidth} className={!fitWidth ? "active" : ""} onClick={() => setFitWidth(false)}>原始大小</button>
                  </div>
                  {!fitWidth && <div className="mail-horizontal-controls" aria-label="横向移动正文">
                    <button type="button" onClick={() => scrollHtmlBody(-360)}><ChevronLeft size={14} />左移</button>
                    <button type="button" onClick={() => scrollHtmlBody(360)}>右移<ChevronRight size={14} /></button>
                  </div>}
                </>}
                <div className="mail-body-switch" aria-label="正文显示方式">
                  <button type="button" aria-pressed={bodyMode === "html"} className={bodyMode === "html" ? "active" : ""} onClick={() => setBodyMode("html")}>原始排版</button>
                  <button type="button" aria-pressed={bodyMode === "text"} className={bodyMode === "text" ? "active" : ""} onClick={() => setBodyMode("text")}>纯文本</button>
                </div>
              </>
            )}
            {canDownload && <a className="text-link" href={`/api/documents/${detail.document_id}/download`}>下载邮件原件</a>}
          </div>
        </div>
        {bodyMode === "html" && Boolean(detail.external_image_count) && <div className="mail-image-notice">
          <span>{externalImages ? "正文图片自动加载，加载会连接图片提供方。" : `已隐藏 ${detail.external_image_count} 张外部图片。`}</span>
          <button type="button" onClick={toggleExternalImages}>{externalImages ? "隐藏外部图片" : "显示外部图片"}</button>
        </div>}
        {bodyMode === "html" && Boolean(detail.unavailable_image_count) && <p className="inline-note">部分内嵌图片缺失、格式不支持或过大，可查看纯文本或下载邮件原件。</p>}
        {detail.body_html && bodyMode === "html" ? (
          <iframe
            ref={bodyFrame}
            className="mail-detail-html"
            title={`邮件正文：${detail.subject}`}
            sandbox="allow-same-origin"
            scrolling="yes"
            referrerPolicy="no-referrer"
            src={`/api/mail-items/${item.id}/body?external_images=${externalImages}&revision=${item.revision}`}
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
        {detail.extractions?.some(job => job.status === "queued") && <p role="status" className="inline-note">附件处理中，解压完成后自动显示文件。</p>}
        {detail.extractions?.some(job => job.status === "needs_review") && <p className="inline-note">部分附件未能完整解压，已生成处理待办；已完成的文件可继续使用。</p>}
        {Boolean(detail.extractions?.length) && <details className="archive-scope"><summary>查看原包来源</summary>{detail.extractions!.map(job => <p key={job.id}>{job.filename} · {job.status === "queued" ? "处理中" : job.status === "succeeded" ? "已展开" : "需处理"} {canDownload && <a className="text-link" href={`/api/documents/${job.document_id}/download`}>下载原包</a>}</p>)}</details>}
        {detail.attachments.length ? (
          <div className="mail-attachment-list">
            {detail.attachments.map((attachment) => (
              <article key={attachment.id}>
                <FileText size={17} />
                <div>
                  <strong>{attachment.filename}</strong>
                  <small>{attachment.archive_document_id ? "压缩包内文件" : "邮件附件"} · {(attachment.size / 1024).toFixed(1)} KB</small>
                </div>
                {canDownload ? (
                  <a className="icon-link" aria-label={`下载 ${attachment.filename}`} href={`/api/documents/${attachment.id}/download`}>
                    <Download size={15} />
                  </a>
                ) : <small>无下载权限</small>}
              </article>
            ))}
          </div>
        ) : <p className="inline-note">{detail.extractions?.length ? "解压后的文件将在这里显示。" : "这封邮件没有归档附件。"}</p>}
      </section>
    </div>
  );
}

