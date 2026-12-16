// WOFF2 is required: Firefox rejects the original TTC source buffer.
// One loader per document. Keep its lifetime independent of report/iframe mounts.
// Load binary data before registering faces, so an aborted CSS font request cannot
// leave an errored FontFace permanently attached to the document's font set.
let pending: Promise<void> | undefined;
const weights = [['Regular', '400'], ['Bold', '700']] as const;
async function loadFace(name: string, weight: string): Promise<FontFace> {
  for (let attempt = 0; ; attempt++) {
    try {
      const response = await fetch(`/report-fonts/v1/ReportSansSC-${name}.woff2`, { cache: attempt ? 'reload' : 'default' });
      if (!response.ok) throw new Error(`Report font HTTP ${response.status}`);
      const face = new FontFace('ReportCJK', await response.arrayBuffer(), { weight, display: 'swap' });
      return await face.load();
    } catch (error) {
      if (attempt >= 1) throw error;
    }
  }
}
export function ensureReportFonts(): Promise<void> {
  if (!pending) {
    pending = Promise.all(weights.map(([name, weight]) => loadFace(name, weight))).then(faces => {
      for (const face of faces) document.fonts.add(face);
    }).catch(error => { pending = undefined; throw error; });
  }
  return pending;
}
