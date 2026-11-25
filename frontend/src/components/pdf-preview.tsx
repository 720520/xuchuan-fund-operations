import { useEffect, useRef, useState } from "react";
import { getDocument, GlobalWorkerOptions, version, type PDFDocumentProxy } from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

GlobalWorkerOptions.workerSrc = workerUrl;

export default function PdfPreview({ src, title }: { src: string; title: string }) {
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null);
  const [page, setPage] = useState(1);
  const [zoom, setZoom] = useState(1);
  const [width, setWidth] = useState(0);
  const [loading, setLoading] = useState(true);
  const [rendering, setRendering] = useState(false);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const viewport = useRef<HTMLDivElement>(null);
  const canvasHost = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    let task: ReturnType<typeof getDocument> | undefined;
    let disposed = false;
    setPdf(null); setLoading(true); setError(""); setPage(1); setZoom(1);
    (async () => {
      try {
        const response = await fetch(src, { credentials: "same-origin", signal: controller.signal });
        if (!response.ok) {
          if (response.status === 401) window.dispatchEvent(new Event("session-expired"));
          const body = await response.json().catch(() => null);
          throw new Error(body?.detail || `原件读取失败（${response.status}）`);
        }
        const data = new Uint8Array(await response.arrayBuffer());
        if (disposed) return;
        const assets = `/pdfjs/${version}/`;
        task = getDocument({
          data, cMapUrl: `${assets}cmaps/`, cMapPacked: true,
          standardFontDataUrl: `${assets}standard_fonts/`,
          // Render font outlines on canvas so preview works under the site's CSP.
          disableFontFace: true, useWasm: false, enableXfa: false,
        });
        const document = await task.promise;
        if (!disposed) setPdf(document);
      } catch (cause) {
        if (!disposed) setError(cause instanceof Error && cause.name === "PasswordException"
          ? "这份 PDF 已加密，请下载后输入密码查看。"
          : cause instanceof Error && /原件|权限|登录|读取/.test(cause.message)
            ? cause.message : "PDF 预览失败，请重试或下载原件查看。");
      } finally {
        if (!disposed) setLoading(false);
      }
    })();
    return () => { disposed = true; controller.abort(); void task?.destroy(); };
  }, [src, attempt]);

  useEffect(() => {
    const element = viewport.current;
    if (!element) return;
    const observer = new ResizeObserver(entries => setWidth(Math.floor(entries[0].contentRect.width)));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!pdf || !width) return;
    let disposed = false;
    let task: ReturnType<Awaited<ReturnType<PDFDocumentProxy["getPage"]>>["render"]> | undefined;
    const host = canvasHost.current!;
    host.replaceChildren();
    setRendering(true); setError("");
    (async () => {
      try {
        const documentPage = await pdf.getPage(page);
        if (disposed) return;
        const original = documentPage.getViewport({ scale: 1 });
        const view = documentPage.getViewport({ scale: Math.max(0.1, (width - 24) / original.width) * zoom });
        const ratio = Math.min(window.devicePixelRatio || 1, 2, Math.sqrt(8_000_000 / (view.width * view.height)));
        const canvas = document.createElement("canvas");
        canvas.width = Math.ceil(view.width * ratio); canvas.height = Math.ceil(view.height * ratio);
        canvas.style.width = `${view.width}px`; canvas.style.height = `${view.height}px`;
        canvas.setAttribute("role", "img"); canvas.setAttribute("aria-label", `${title}，第 ${page} 页`);
        task = documentPage.render({ canvas, viewport: view, transform: [ratio, 0, 0, ratio, 0, 0] });
        await task.promise;
        if (!disposed) { host.replaceChildren(canvas); viewport.current?.scrollTo(0, 0); }
      } catch {
        if (!disposed) setError("这一页未能显示，请重试或下载原件查看。");
      } finally {
        if (!disposed) setRendering(false);
      }
    })();
    return () => { disposed = true; task?.cancel(); host.replaceChildren(); };
  }, [pdf, page, width, zoom, title]);

  return <section className="pdf-preview" aria-label={title}>
    <div className="pdf-preview-toolbar" role="toolbar" aria-label="PDF 阅读工具">
      <button type="button" onClick={() => setPage(value => value - 1)} disabled={!pdf || page <= 1}>上一页</button>
      <span aria-live="polite">{pdf ? `第 ${page} / ${pdf.numPages} 页` : "PDF"}</span>
      <button type="button" onClick={() => setPage(value => value + 1)} disabled={!pdf || page >= pdf.numPages}>下一页</button>
      <button type="button" aria-label="缩小" disabled={!pdf || zoom <= 0.5} onClick={() => setZoom(value => Math.max(0.5, value - 0.25))}>−</button>
      <button type="button" disabled={!pdf} onClick={() => setZoom(1)}>适宽</button>
      <button type="button" aria-label="放大" disabled={!pdf || zoom >= 3} onClick={() => setZoom(value => Math.min(3, value + 0.25))}>＋</button>
    </div>
    <div className="pdf-preview-viewport" ref={viewport} aria-busy={loading || rendering}>
      {(loading || rendering) && <div className="pdf-preview-message" role="status">{loading ? "正在读取原件…" : "正在显示页面…"}</div>}
      {error && <div className="pdf-preview-message" role="alert"><p>{error}</p><button type="button" onClick={() => setAttempt(value => value + 1)}>重新加载</button></div>}
      <div className="pdf-preview-canvas" ref={canvasHost} />
    </div>
  </section>;
}
