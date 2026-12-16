import { createRoot } from "react-dom/client";
import { ReportDocument } from "./ReportDocument";
import type { PreviewSnapshot } from "./types";
import "./report.css";
import { ensureReportFonts } from "./report-fonts";

const root = createRoot(document.getElementById("root")!);
let generation = 0;
async function render(input: PreviewSnapshot) {
  if (!input || !["weekly-preview/1", "weekly-draft/1"].includes(input.schema_version)) return;
  const current = ++generation;
  window.__REPORT_READY__ = false;
  window.__REPORT_ERROR__ = undefined;
  document.title = `${input.editorial?.title || input.product.name} · 产品周报`;
  root.render(<ReportDocument report={input} />);
  await new Promise<void>(done => requestAnimationFrame(() => requestAnimationFrame(() => done())));
  try {
    await ensureReportFonts();
    await document.fonts.ready;
    await Promise.all([...document.querySelectorAll("[data-report-root] img")].map(img => (img as HTMLImageElement).decode()));
  } catch {
    if (current === generation) {
      window.__REPORT_ERROR__ = "字体或图片加载失败";
      window.parent.postMessage({ type: "weekly-report-error", message: "报告字体或图片暂未加载，请重试预览。" }, location.origin);
    }
    return;
  }
  await new Promise<void>(done => requestAnimationFrame(() => requestAnimationFrame(() => done())));
  if (current !== generation) return;
  window.__REPORT_READY__ = true;
  window.parent.postMessage({ type: "weekly-report-height", height: document.querySelector("[data-report-root]")?.getBoundingClientRect().height }, location.origin);
}
window.addEventListener("message", event => {
  if (event.origin === location.origin && event.source === window.parent && event.data?.type === "weekly-report-preview") {
    void render(event.data.snapshot);
  }
});
if (window.__REPORT_INPUT__) void render(window.__REPORT_INPUT__);
else root.render(<p style={{ padding: 32 }}>请选择或新建周报草稿。</p>);
