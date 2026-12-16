import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { CanvasDocument } from './CanvasDocument';
import { ensureReportFonts } from './report-fonts';
import type { CanvasLayout } from './canvas-model';
import type { PreviewSnapshot } from './types';

// Measure at export size, independently of the editor zoom and selected product.
export async function checkLayout(layout: CanvasLayout, snapshot: PreviewSnapshot): Promise<number> {
  await ensureReportFonts();
  const host = document.createElement('div');
  host.style.cssText = 'position:fixed;left:-100000px;top:0;width:1280px;pointer-events:none;';
  host.setAttribute('aria-hidden', 'true'); document.body.appendChild(host);
  const root = createRoot(host);
  try {
    flushSync(() => root.render(<CanvasDocument layout={layout} report={snapshot} />));
    await Promise.all([...host.querySelectorAll('img')].map(img => img.decode()));
    await new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    return [...host.querySelectorAll<HTMLElement>('[data-canvas-text]')].filter(e => e.scrollHeight > (e.parentElement?.clientHeight || 0) + 2 || e.scrollWidth > e.clientWidth + 2).length;
  } finally { root.unmount(); host.remove(); }
}
