// Production entry: JSON stdin -> frozen PNG/JPG/PDF in a private export directory.
import { createServer } from 'node:http';
import { readFile, writeFile } from 'node:fs/promises';
import { resolve, extname, sep } from 'node:path';
import { createRequire } from 'node:module';
import { createHash } from 'node:crypto';
const root = resolve(import.meta.dirname, '../..');
const require = createRequire(resolve(root, 'frontend/package.json'));
const { chromium } = require('playwright');
const destination = resolve(process.argv[2]);
const web = resolve(process.env.REPORT_WEB_DIR || resolve(root, 'frontend/dist'));
const fonts = resolve(web, 'report-fonts/v1');
const sha = value => createHash('sha256').update(value).digest('hex');
let input = '';
for await (const chunk of process.stdin) { input += chunk; if (input.length > 6000000) throw new Error('Snapshot too large'); }
const snapshot = JSON.parse(input);
if (snapshot.schema_version !== 'weekly-draft/1' || snapshot.data_status !== 'unverified_draft' || snapshot.template_version !== '1.1') throw new Error('Unsupported snapshot');
const server = createServer(async (request, response) => {
  try {
    const path = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
    const file = resolve(web, '.' + path);
    if (!file.startsWith(web + sep)) throw new Error('Invalid path');
    response.setHeader('Content-Type', ({ '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.woff2': 'font/woff2' })[extname(file)] || 'application/octet-stream');
    response.end(await readFile(file));
  } catch { response.writeHead(404); response.end(); }
});
await new Promise(done => server.listen(0, '127.0.0.1', done));
const origin = `http://127.0.0.1:${server.address().port}`;
let browser;
try {
  browser = await chromium.launch({ headless: true, ...(process.env.REPORT_CHROMIUM_PATH ? { executablePath: process.env.REPORT_CHROMIUM_PATH } : {}) });
  const context = await browser.newContext({ viewport: { width: 1280, height: 1000 }, deviceScaleFactor: 2, locale: 'zh-CN', timezoneId: 'Asia/Shanghai', reducedMotion: 'reduce' });
  await context.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  await context.addInitScript(data => { window.__REPORT_INPUT__ = data; }, snapshot);
  const page = await context.newPage(), errors = [];
  page.on('pageerror', error => errors.push(String(error)));
  await page.goto(`${origin}/weekly-report-preview.html`);
  await page.waitForFunction(() => window.__REPORT_READY__ || window.__REPORT_ERROR__, undefined, { timeout: 30000 });
  if (errors.length || await page.evaluate(() => !!window.__REPORT_ERROR__)) throw new Error('Report page failed');
  const checks = await page.evaluate(() => ({
    font: document.fonts.check('20px ReportCJK') && document.fonts.check('700 20px ReportCJK'),
    overflow: [...document.querySelectorAll('td,th,h1,p')].filter(e => e.scrollWidth > e.clientWidth + 2).length,
    canvasOverflow: [...document.querySelectorAll('[data-canvas-text]')].filter(e => e.scrollHeight > e.parentElement.clientHeight + 2 || e.scrollWidth > e.clientWidth + 2).length,
    height: document.querySelector('[data-report-root]').getBoundingClientRect().height,
  }));
  if (checks.canvasOverflow) throw new Error('CANVAS_CONTENT_OVERFLOW');
  if (checks.height > 24000) throw new Error('REPORT_TOO_LONG');
  if (!checks.font || checks.overflow || checks.canvasOverflow) throw new Error('Report layout failed validation');
  const manifest = { browser: browser.version(), template_version: snapshot.template_version, snapshot_sha256: sha(input), revision: snapshot.saved_revision, checks, files: {}, fonts: {} };
  for (const name of ['Regular', 'Bold']) manifest.fonts[name] = sha(await readFile(resolve(fonts, `ReportSansSC-${name}.woff2`)));
  for (const kind of ['png', 'jpg']) {
    const bytes = await page.locator('[data-report-root]').screenshot({ path: resolve(destination, `report.${kind}`), type: kind === 'jpg' ? 'jpeg' : 'png', ...(kind === 'jpg' ? { quality: 94 } : {}) });
    manifest.files[kind] = { sha256: sha(bytes), size: bytes.length };
  }
  await page.emulateMedia({ media: 'print' });
  await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
  const canvas = snapshot.editorial?.layout_mode === 'canvas' ? snapshot.editorial.canvas : null;
  if (canvas) {
    const height = canvas.paginate ? 1810 : canvas.height;
    await page.addStyleTag({ content: `@page { size: ${canvas.width}px ${height}px; margin: 0; } body { margin: 0; }` });
    if (height < canvas.height) {
      // Raster exports stay continuous. For print, crop the same frozen DOM into sheets.
      await page.evaluate(({ height, width, pages }) => {
        const source = document.querySelector('.wc-page');
        const sheets = document.createDocumentFragment();
        for (let i = 0; i < pages; i++) {
          const sheet = document.createElement('div');
          Object.assign(sheet.style, {width: width+'px', height: height+'px', position: 'relative',
            overflow: 'hidden', breakAfter: i + 1 === pages ? 'auto' : 'page'});
          const copy = source.cloneNode(true);
          copy.style.position = 'absolute';
          copy.style.top = (-height*i)+'px';
          sheet.append(copy);
          sheets.append(sheet);
        }
        document.body.replaceChildren(sheets);
      }, { height, width: canvas.width, pages: canvas.height / height });
    }
  }
  const pdf = await page.pdf({ path: resolve(destination, 'report.pdf'), preferCSSPageSize: true, printBackground: true,
    displayHeaderFooter: !canvas, headerTemplate: '<div></div>', footerTemplate: `<div style="font-size:8px;color:#888;width:100%;text-align:center">DRAFT · V${Number(snapshot.saved_revision)} · <span class="pageNumber"></span> / <span class="totalPages"></span></div>` });
  manifest.files.pdf = { sha256: sha(pdf), size: pdf.length };
  await writeFile(resolve(destination, 'snapshot.json'), input);
  await writeFile(resolve(destination, 'manifest.json'), JSON.stringify(manifest, null, 2));
} finally {
  if (browser) await browser.close();
  await new Promise(done => server.close(done));
}
