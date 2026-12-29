import { useEffect, useEffectEvent, useRef, useState } from "react";
import type { ReportCell } from "./reader-model";
import type { PreviewSnapshot } from "./types";

type Props = {
  snapshot: PreviewSnapshot;
  zoom?: number | null;
  onScale?: (percent: number) => void;
  activeShare?: string;
  activeKey?: string;
  onCells?: (cells: ReportCell[]) => void;
  onMetric?: (share: string, key: string) => void;
};

export function ReportPreview({ snapshot, zoom, onScale, activeShare, activeKey, onMetric, onCells }: Props) {
  const frame = useRef<HTMLIFrameElement>(null), host = useRef<HTMLDivElement>(null);
  const [previewError, setPreviewError] = useState("");
  const [width, setWidth] = useState(640), [height, setHeight] = useState(2200);
  const [paint, painted] = useState(0);
  const send = () => frame.current?.contentWindow?.postMessage({ type: "weekly-report-preview", snapshot }, location.origin);
  useEffect(send, [snapshot]);
  useEffect(() => {
    const observer = new ResizeObserver(entries => setWidth(entries[0].contentRect.width));
    if (host.current) observer.observe(host.current);
    const message = (event: MessageEvent) => {
      if (event.origin !== location.origin || event.source !== frame.current?.contentWindow) return;
      if (event.data?.type === "weekly-report-height" && Number.isFinite(event.data.height)) {
        setHeight(Math.min(24000, event.data.height));
        painted(n => n + 1);
        setPreviewError("");
      }
      if (event.data?.type === "weekly-report-error") setPreviewError("报告字体或图片暂未加载，请重试预览。");
    };
    window.addEventListener("message", message);
    return () => { observer.disconnect(); window.removeEventListener("message", message); };
  }, []);
  const scale = zoom ? zoom / 100 : Math.min(1, width / 1280);
  useEffect(() => onScale?.(Math.round(scale * 100)), [scale, onScale]);

  const selectMetric = useEffectEvent((share: string, key: string) => onMetric?.(share, key));
  // Only the live viewer enhances cells. The same document rendered for export stays unchanged.
  useEffect(() => {
    const doc = frame.current?.contentDocument;
    if (!paint || !doc || !onCells) return;
    const cells = doc.querySelectorAll<HTMLElement>("[data-rp-key][data-rp-share]");
    onCells(Array.from(cells, cell => ({ share: cell.dataset.rpShare!, key: cell.dataset.rpKey! })));
    function pick(event: Event) {
      const cell = event.currentTarget as HTMLElement;
      selectMetric(cell.dataset.rpShare!, cell.dataset.rpKey!);
    }
    function keyboard(event: KeyboardEvent) {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      pick(event);
    }
    cells.forEach(cell => {
      cell.tabIndex = 0;
      cell.setAttribute("role", "button");
      cell.title = "查看并核对指标";
      cell.addEventListener("click", pick);
      cell.addEventListener("keydown", keyboard);
    });
    return () => cells.forEach(cell => {
      cell.removeEventListener("click", pick);
      cell.removeEventListener("keydown", keyboard);
    });
  }, [paint, onCells]);

  useEffect(() => {
    const node = host.current;
    const doc = frame.current?.contentDocument;
    if (!node || !paint || !doc || !onCells) return;
    const cells = doc.querySelectorAll<HTMLElement>("[data-rp-key][data-rp-share]");
    cells.forEach(cell => {
      cell.setAttribute("aria-pressed", String(cell.dataset.rpShare === activeShare && cell.dataset.rpKey === activeKey));
    });
    const target = doc.querySelector<HTMLElement>('[data-rp-key][aria-pressed="true"]');
    if (!target) return;
    const box = target.getBoundingClientRect();
    const scroll = (start: number, end: number, position: number, size: number) =>
      start < position || end > position + size ? Math.max(0, (start + end - size) / 2) : position;
    node.scrollTop = scroll(box.top * scale, box.bottom * scale, node.scrollTop, node.clientHeight);
    node.scrollLeft = scroll(box.left * scale, box.right * scale, node.scrollLeft, node.clientWidth);
  }, [activeKey, activeShare, scale, paint, onCells]);

  return <div ref={host} className="wr-preview-scroll">
    {previewError && <p role="alert">{previewError}<button onClick={() => { setPreviewError(""); send(); }}>重试预览</button></p>}
    {!paint && <p role="status">正在加载报告字体与版式…</p>}
    <div className="wr-preview-host" style={{ width: 1280 * scale, height: height * scale }}>
      <iframe ref={frame} title="周报实时预览" src="/weekly-report-preview.html" onLoad={send}
        style={{ width: 1280, height, transform: `scale(${scale})`, transformOrigin: "top left", border: 0, display: "block" }} />
    </div>
  </div>;
}
