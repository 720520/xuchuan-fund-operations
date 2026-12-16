// Local, isolated phase-one exporter. Never connects to the business API.
import { createServer } from 'node:http';
import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { resolve, extname, sep } from 'node:path';
import { createRequire } from 'node:module';
import { createHash } from 'node:crypto';
const require = createRequire(import.meta.url);
const { chromium } = require('playwright');
const root = resolve(import.meta.dirname, '../..');
const web = resolve(root, 'runtime/weekly-report-preview-web');
const output = resolve(process.argv[2] || resolve(root, 'outputs/weekly-reports-phase1-20261214'));
const fixtures = resolve(root, 'backend/tests/fixtures/weekly_reports');
const fonts = resolve(web, 'report-fonts/v1');
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
await mkdir(output, { recursive: true });
const server = createServer(async (req, res) => {
  try {
    const path = decodeURIComponent(new URL(req.url, 'http://localhost').pathname);
    const file = resolve(web, '.' + path);
    if (!file.startsWith(web + sep)) throw new Error('Invalid path');
    const bytes = await readFile(file);
    res.setHeader('Content-Type', ({ '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.woff2': 'font/woff2' })[extname(file)] || 'application/octet-stream');
    res.end(bytes);
  } catch { res.writeHead(404); res.end(); }
});
await new Promise(done => server.listen(0, '127.0.0.1', done));
const origin = `http://127.0.0.1:${server.address().port}`;
let browser;
try {
  browser = await chromium.launch({ headless: true, ...(process.env.REPORT_CHROMIUM_PATH ? { executablePath: process.env.REPORT_CHROMIUM_PATH } : {}) });
  const manifest = { generated_at: new Date().toISOString(), playwright: require('playwright/package.json').version, browser: browser.version(), external_network: 'blocked', reports: [], fonts: {} };
  for (const name of ['Regular', 'Bold']) manifest.fonts[name] = sha(await readFile(resolve(fonts, `ReportSansSC-${name}.woff2`)));
  const standard = JSON.parse(await readFile(resolve(fixtures, 'standard.json'), 'utf8'));
  const monthly = JSON.parse(await readFile(resolve(fixtures, 'monthly.json'), 'utf8'));
  const stress = structuredClone(monthly);
  stress.product.name = '长名称排版测试·吉余多策略量化股指贵金属组合投资私募证券投资基金特别份额';
  stress.strategy_text = Array.from({ length: 16 }, (_, i) => `长文案测试 ${i + 1}。${monthly.strategy_text}`).join('\n');
  stress.monthly = Array.from({ length: 8 }, (_, i) => ({ ...monthly.monthly[0], year: 2019 + i }));
  stress.notice = '极限排版测试：复制文案与月度行仅验证分页，不表示真实历史。';
  const jobs = [
    ['天乙1号-标准版-排版样张', standard, false],
    ['美提斯2号-月度版-排版样张', monthly, false],
    ['长名称长文案八年月表-压力样张', stress, true],
  ];
  for (const [name, snapshot, isStress] of jobs) {
    const started = performance.now();
    const folder = isStress ? resolve(root, 'runtime/weekly-report-phase1-20261214/stress') : output;
    await mkdir(folder, { recursive: true });
    const context = await browser.newContext({ viewport: { width: 1280, height: 1000 }, deviceScaleFactor: 2, locale: 'zh-CN', timezoneId: 'Asia/Shanghai', reducedMotion: 'reduce' });
    const errors = [], blocked = [];
    await context.route('**/*', route => {
      if (new URL(route.request().url()).origin !== origin) { blocked.push(route.request().url()); return route.abort(); }
      return route.continue();
    });
    await context.addInitScript(data => { window.__REPORT_INPUT__ = data; }, snapshot);
    const page = await context.newPage();
    page.on('pageerror', err => errors.push(String(err)));
    await page.goto(`${origin}/weekly-report-preview.html`);
    await page.waitForFunction(() => window.__REPORT_READY__ || window.__REPORT_ERROR__, undefined, { timeout: 30000 });
    const checks = await page.evaluate(() => {
      const root = document.querySelector('[data-report-root]');
      return {
        ready: window.__REPORT_READY__,
        fonts: document.fonts.check('20px ReportCJK') && document.fonts.check('700 20px ReportCJK'),
        overflow: [...root.querySelectorAll('td,th,h1,p,.info-grid>div,.report-header,.report-body')].filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent.slice(0, 80)),
        rootWidth: root.getBoundingClientRect().width, pointCount: window.__REPORT_INPUT__.chart_points.length,
      };
    });
    if (!checks.ready || !checks.fonts || checks.overflow.length || errors.length || blocked.length) throw new Error(JSON.stringify({ name, checks, errors, blocked }));
    const snapshotBytes = JSON.stringify(snapshot, null, 2) + '\n';
    await writeFile(resolve(folder, `${name}.json`), snapshotBytes);
    const hashes = {}, sizes = {};
    for (const extension of ['png', 'jpg']) {
      const path = resolve(folder, `${name}.${extension}`);
      const bytes = await page.locator('[data-report-root]').screenshot({ path, type: extension === 'jpg' ? 'jpeg' : 'png', ...(extension === 'jpg' ? { quality: 94 } : {}), animations: 'disabled' });
      hashes[extension] = sha(bytes);
      sizes[extension] = bytes.length;
      if (extension === 'png') checks.image = { width: bytes.readUInt32BE(16), height: bytes.readUInt32BE(20) };
    }
    await page.emulateMedia({ media: 'print' });
    await page.waitForFunction(height => document.querySelector('.recharts-surface')?.getAttribute('height') === height, snapshot.template === 'monthly' ? '200' : '260');
    const pdf = await page.pdf({ path: resolve(folder, `${name}.pdf`), preferCSSPageSize: true, printBackground: true, displayHeaderFooter: true, headerTemplate: '<div></div>', footerTemplate: '<div style="font-size:8px;color:#888;width:100%;text-align:center">LAYOUT DEMO · <span class="pageNumber"></span> / <span class="totalPages"></span></div>' });
    hashes.pdf = sha(pdf); sizes.pdf = pdf.length;
    manifest.reports.push({ name, stress: isStress, folder, checks, errors, blocked, elapsed_ms: Math.round(performance.now() - started), snapshot_sha256: sha(snapshotBytes), hashes, sizes });
    await context.close();
    console.log(`Rendered ${name}: ${checks.image.width}×${checks.image.height}`);
  }
  await writeFile(resolve(output, 'render-validation.json'), JSON.stringify(manifest, null, 2) + '\n');
  await writeFile(resolve(output, '样张预览.html'), `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>周报排版样张</title><style>body{font:16px sans-serif;background:#eef1f6;margin:32px}main{display:flex;gap:24px;align-items:flex-start}section{width:50%}img{width:100%;box-shadow:0 4px 20px #ccd}a{color:#3569ad}p{line-height:1.7}</style><h1>产品周报 · 第一阶段样张</h1><p>所有收益与曲线均为合成数据。产品资料待业务核定。点击图片查看原图。</p><main>${jobs.filter(j => !j[2]).map(([name]) => `<section><h2>${name}</h2><p><a href="${name}.pdf">A4 PDF</a> · <a href="${name}.jpg">高清 JPG</a></p><a href="${name}.png"><img src="${name}.png" alt="${name}"></a></section>`).join('')}</main></html>`);
} finally {
  if (browser) await browser.close();
  await new Promise(done => server.close(done));
}
