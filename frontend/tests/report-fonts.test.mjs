import test from 'node:test';
import assert from 'node:assert/strict';

// Fresh module instances emulate independent documents without adding test-only exports.
test('report fonts share one in-flight load across editors and subsequent edits', async () => {
  const original = { fetch: globalThis.fetch, FontFace: globalThis.FontFace, document: globalThis.document };
  let calls = 0; const faces = [];
  try {
    globalThis.fetch = async (url) => { assert.match(url, /^\/report-fonts\/v1\/ReportSansSC-(Regular|Bold)\.woff2$/); calls++; return { ok: true, arrayBuffer: async () => new ArrayBuffer(8) }; };
    globalThis.FontFace = class { constructor(family, bytes, options) { this.family = family; this.weight = options.weight; } async load() { return this; } };
    globalThis.document = { fonts: { add: face => faces.push(face) } };
    const { ensureReportFonts } = await import('../src/features/weekly-reports/report-fonts.ts?shared');
    await Promise.all(Array.from({ length: 20 }, () => ensureReportFonts()));
    await ensureReportFonts();
    assert.equal(calls, 2); assert.deepEqual(faces.map(f => f.weight), ['400', '700']);
  } finally { Object.assign(globalThis, original); }
});

test('report fonts recover from a cancelled request and register only loaded faces', async () => {
  const original = { fetch: globalThis.fetch, FontFace: globalThis.FontFace, document: globalThis.document };
  const attempts = new Map(); const faces = [];
  try {
    globalThis.fetch = async (url, options) => {
      const attempt = (attempts.get(url) || 0) + 1; attempts.set(url, attempt);
      if (attempt === 1) throw new TypeError('Network request cancelled');
      assert.equal(options.cache, 'reload');
      return { ok: true, arrayBuffer: async () => new ArrayBuffer(8) };
    };
    globalThis.FontFace = class { async load() { this.loaded = true; return this; } };
    globalThis.document = { fonts: { add: face => { assert.equal(face.loaded, true); faces.push(face); } } };
    const { ensureReportFonts } = await import('../src/features/weekly-reports/report-fonts.ts?transient');
    await ensureReportFonts(); assert.equal(faces.length, 2); assert.deepEqual([...attempts.values()], [2, 2]);
  } finally { Object.assign(globalThis, original); }
});

test('a failed load can be retried in the same document after the service recovers', async () => {
  const original = { fetch: globalThis.fetch, FontFace: globalThis.FontFace, document: globalThis.document };
  let available = false; const faces = [];
  try {
    globalThis.fetch = async () => ({ ok: available, status: available ? 200 : 503, arrayBuffer: async () => new ArrayBuffer(8) });
    globalThis.FontFace = class { async load() { return this; } };
    globalThis.document = { fonts: { add: face => faces.push(face) } };
    const { ensureReportFonts } = await import('../src/features/weekly-reports/report-fonts.ts?retry');
    await assert.rejects(ensureReportFonts(), /503/); assert.equal(faces.length, 0);
    // Let the other parallel face finish failing before emulating recovery.
    await new Promise(resolve => setImmediate(resolve));
    available = true; await ensureReportFonts(); assert.equal(faces.length, 2);
  } finally { Object.assign(globalThis, original); }
});

test('bundled report faces are real WOFF2 files matching the versioned manifest', async () => {
  const { readFile } = await import('node:fs/promises');
  const { createHash } = await import('node:crypto');
  const base = new URL('../public/report-fonts/v1/', import.meta.url);
  const manifest = JSON.parse(await readFile(new URL('manifest.json', base), 'utf8'));
  for (const weight of ['Regular', 'Bold']) {
    const name = `ReportSansSC-${weight}.woff2`, bytes = await readFile(new URL(name, base));
    assert.equal(bytes.subarray(0, 4).toString(), 'wOF2');
    assert.equal(bytes.length, manifest.files[name].bytes);
    assert.equal(createHash('sha256').update(bytes).digest('hex'), manifest.files[name].sha256);
  }
});
