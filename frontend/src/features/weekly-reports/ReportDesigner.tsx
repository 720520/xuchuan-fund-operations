import { useEffect, useMemo, useState } from 'react';
import { api, post, put, downloadFile, useResource, type Product } from '../../api';
import { Button } from '../../components/ui/button';
import { CanvasEditor } from './CanvasEditor';
import { createReportId, type CanvasLayout } from './canvas-model';
import type { PreviewSnapshot, ReportDraft, ReportExport } from './types';
import { blankCanvas, systemCanvas, placeholderSnapshot, type SavedTemplate } from './designer-model';
import type { MetricDefinition, MetricScope } from './metric-types';
import { checkLayout } from './check-layout';

type Target = { product_id: string; share_id: string; label: string };
type BatchItem = Target & { request_id: string; snapshot?: PreviewSnapshot; overflow?: number; checked?: boolean; error?: string; draft?: ReportDraft; exported?: ReportExport };
type Batch = { canvas: CanvasLayout; date: string; signature: string; items: BatchItem[] };
export function ReportDesigner({ managerId, products, canDownload, seed, metricDefinitions, metricsRevision, onManageMetrics, onBack, onOpen, onCreated }: {
  managerId: string; products: Product[]; canDownload: boolean; seed: CanvasLayout;
  metricDefinitions: MetricDefinition[]; metricsRevision: number; onManageMetrics: (scope: MetricScope) => void;
  onBack: () => void; onOpen: (draft: ReportDraft) => void; onCreated: () => void;
}) {
  const [canvas, setCanvas] = useState(seed), [name, setName] = useState('未命名模板');
  const [baseline, setBaseline] = useState(JSON.stringify({ canvas: seed, name: '未命名模板' }));
  const [source, setSource] = useState<SavedTemplate | null>(null), [editorKey, setEditorKey] = useState(0);
  const [templatesRevision, setTemplatesRevision] = useState(0), [offset, setOffset] = useState(0);
  const templates = useResource<{ total: number; items: SavedTemplate[] }>(`/managers/${managerId}/weekly-report-templates?limit=20&offset=${offset}`, templatesRevision);
  const [busy, setBusy] = useState(''), [error, setError] = useState(''), [message, setMessage] = useState('');
  const [date, setDate] = useState(() => new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' }).format(new Date()));
  const [productId, setProductId] = useState(''), [shareId, setShareId] = useState(''), [snapshot, setSnapshot] = useState<PreviewSnapshot | null>(null);
  const [previewError, setPreviewError] = useState(''), [previewLoading, setPreviewLoading] = useState(false);
  const [selected, setSelected] = useState<string[]>([]), [search, setSearch] = useState(''), [batch, setBatch] = useState<Batch | null>(null);
  const dirty = baseline !== JSON.stringify({ canvas, name });
  const activeProducts = products.filter(p => p.lifecycle_status !== 'archived');
  const product = activeProducts.find(p => p.id === productId);
  const targets = useMemo<Target[]>(() => products.filter(p => p.lifecycle_status !== 'archived').flatMap(p => p.shares.map(s => ({ product_id: p.id, share_id: s.id, label: `${p.name} · ${s.name}` }))), [products]);
  const signature = JSON.stringify({ canvas, date, metricsRevision, selected: [...selected].sort() });
  const batchCurrent = batch?.signature === signature;
  const placeholder = placeholderSnapshot();
  for (const definition of metricDefinitions) placeholder.metrics[definition.key] = { raw: null, display: `[${definition.name}]`, status: 'unavailable', label: definition.name };
  const preview = snapshot || placeholder;
  function inspectMetric(key?: string) { onManageMetrics({ product_id: productId, share_id: shareId, report_date: date, key }); }
  function mayLeave() { return !busy && (!dirty || window.confirm('版式有尚未保存为模板的修改，确定放弃并切换吗？')); }
  useEffect(() => {
    const unload = (e: BeforeUnloadEvent) => { if (dirty || busy) { e.preventDefault(); e.returnValue = ''; } };
    const leave = (e: Event) => { if (busy || (dirty && !window.confirm('版式尚未保存为模板，确定离开吗？'))) e.preventDefault(); };
    window.addEventListener('beforeunload', unload); window.addEventListener('weekly-report-before-leave', leave);
    return () => { window.removeEventListener('beforeunload', unload); window.removeEventListener('weekly-report-before-leave', leave); };
  }, [dirty, busy]);
  useEffect(() => {
    let active = true; setSnapshot(null); setPreviewError('');
    if (!productId || !shareId || !date) { setPreviewLoading(false); return; }
    setPreviewLoading(true);
    post<PreviewSnapshot>(`/managers/${managerId}/weekly-report-preview`, { product_id: productId, share_id: shareId, report_date: date }).then(
      value => { if (active) setSnapshot(value); }, e => { if (active) setPreviewError(e.message); }
    ).finally(() => { if (active) setPreviewLoading(false); });
    return () => { active = false; };
  }, [managerId, productId, shareId, date, metricsRevision]);
  async function run(label: string, task: () => Promise<void>) {
    setBusy(label); setError(''); setMessage('');
    try { await task(); } catch (e) { setError((e as Error).message); } finally { setBusy(''); }
  }
  function load(layout: CanvasLayout, title: string, saved: SavedTemplate | null = null) {
    setCanvas(structuredClone(layout)); setName(title); setSource(saved); setBatch(null);
    setBaseline(JSON.stringify({ canvas: layout, name: title })); setEditorKey(k => k + 1);
    setError(''); setMessage('');
  }
  async function openTemplate(id: string, revision?: number) {
    if (!mayLeave()) return;
    await run('正在加载模板', async () => { const saved = await api<SavedTemplate>(`/weekly-report-templates/${id}${revision ? `?revision=${revision}` : ''}`); load(saved.canvas, saved.name, saved); });
  }
  async function saveTemplate(copy = false) {
    await run('正在保存模板', async () => {
      const saved = source && !copy ? await put<SavedTemplate>(`/weekly-report-templates/${source.id}`, { name, canvas, revision: source.revision }) : await post<SavedTemplate>(`/managers/${managerId}/weekly-report-templates`, { name, canvas });
      setSource(saved); setCanvas(saved.canvas); setName(saved.name); setBaseline(JSON.stringify({ canvas: saved.canvas, name: saved.name }));
      setTemplatesRevision(r => r + 1); setMessage(`模板已保存为 V${saved.revision}，已有周报保持原样。`);
    });
  }
  async function inspectBatch() {
    if (batch?.items.some(i => i.draft) && !window.confirm('当前生成结果已保存在草稿列表。开始检查新批次吗？')) return;
    await run('正在检查所选产品', async () => {
      const next: Batch = { canvas: structuredClone(canvas), date, signature, items: targets.filter(t => selected.includes(t.share_id)).map(t => ({ ...t, request_id: createReportId() })) };
      setBatch({ ...next, items: [...next.items] });
      for (let index = 0; index < next.items.length; index++) {
        const item = next.items[index]; setBusy(`正在检查 ${index + 1}/${next.items.length}`);
        try {
          item.snapshot = await post<PreviewSnapshot>(`/managers/${managerId}/weekly-report-preview`, { product_id: item.product_id, share_id: item.share_id, report_date: date });
          item.overflow = await checkLayout(next.canvas, item.snapshot); item.checked = true;
          if (item.overflow) item.error = `${item.overflow} 个元素文字溢出，请调整版式后重新检查`;
        } catch (e) { item.error = (e as Error).message; }
        setBatch({ ...next, items: [...next.items] });
      }
    });
  }
  async function generate() {
    if (!batch || !batchCurrent) return;
    await run('正在生成周报', async () => {
      const next = { ...batch, items: batch.items.map(i => ({ ...i })) };
      for (let index = 0; index < next.items.length; index++) {
        const item = next.items[index];
        if (item.draft || !item.checked || item.overflow) continue;
        setBusy(`正在生成 ${index + 1}/${next.items.length}`); item.error = undefined;
        try {
          item.draft = await post<ReportDraft>(`/managers/${managerId}/weekly-reports`, { product_id: item.product_id, share_id: item.share_id, report_date: next.date, canvas: next.canvas, request_id: item.request_id });
          onCreated();
        } catch (e) { item.error = (e as Error).message; }
        setBatch({ ...next, items: [...next.items] });
      }
      setMessage(`已生成 ${next.items.filter(i => i.draft).length}/${next.items.length} 份周报，可逐份打开修改。`);
    });
  }
  async function exportBatch(kind: 'png' | 'jpg' | 'pdf') {
    if (!batch) return;
    await run('正在导出', async () => {
      const next = { ...batch, items: batch.items.map(i => ({ ...i })) };
      for (let index = 0; index < next.items.length; index++) {
        const item = next.items[index]; if (!item.draft || item.exported) continue;
        setBusy(`正在导出 ${index + 1}/${next.items.length}`); item.error = undefined;
        try { item.exported = await post<ReportExport>(`/weekly-reports/${item.draft.id}/exports`, { revision: item.draft.revision }); }
        catch (e) { item.error = (e as Error).message; }
        setBatch({ ...next, items: [...next.items] });
      }
      const ids = next.items.flatMap(i => i.exported ? [i.exported.id] : []);
      if (!ids.length) throw new Error('没有成功导出的文件，请查看各项提示。');
      await downloadFile('/weekly-report-bundle', `周报-${next.date}-${kind}.zip`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ export_ids: ids, kind }) });
      setMessage(`已打包 ${ids.length} 份 ${kind.toUpperCase()}；失败项可修正后单独打开导出，或重试本批导出。`);
    });
  }
  return <section className="wr-designer">
    <div className="wr-actions"><strong>先设计版式，再选择产品</strong><Button variant="outline" disabled={!!busy} onClick={() => { if (mayLeave()) onBack(); }}>返回报表列表</Button>{busy && <span role="status">{busy}…</span>}</div>
    <div className="wr-template-picker"><strong>1 · 选择起点</strong><div className="wr-actions">
      <Button variant="outline" disabled={!!busy} onClick={() => { if (mayLeave()) load(blankCanvas(), '未命名模板'); }}>空白画布</Button>
      <Button variant="outline" disabled={!!busy} onClick={() => { if (mayLeave()) load(systemCanvas('standard'), '标准产品周报'); }}>系统模板 · 标准产品周报</Button>
      <Button variant="outline" disabled={!!busy} onClick={() => { if (mayLeave()) load(systemCanvas('compact'), '简洁净值周报'); }}>系统模板 · 简洁净值周报</Button>
    </div><details><summary>我的模板 · {templates.data?.total || 0}</summary><div className="wr-template-grid">{templates.data?.items.map(t => <button disabled={!!busy} key={t.id} onClick={() => void openTemplate(t.id)}><strong>{t.name}</strong><small>V{t.revision} · 加载后可修改</small></button>)}</div>{templates.error && <p role="alert">{templates.error}</p>}<div className="wr-actions"><button disabled={!!busy || offset === 0} onClick={() => setOffset(o => o - 20)}>上一页模板</button><button disabled={!!busy || offset + 20 >= (templates.data?.total || 0)} onClick={() => setOffset(o => o + 20)}>下一页模板</button></div></details></div>
    <div className="wr-create"><label>模板名称<input aria-label="模板名称" value={name} disabled={!!busy} maxLength={100} onChange={e => setName(e.target.value)} /></label>
      {source && <label>模板版本<select aria-label="模板历史版本" value={source.revision} disabled={!!busy} onChange={e => void openTemplate(source.id, Number(e.target.value))}>{Array.from({ length: source.latest_revision }, (_, i) => source.latest_revision - i).map(v => <option key={v} value={v}>V{v}{v === source.latest_revision ? '（最新）' : '（历史）'}</option>)}</select></label>}
      <Button disabled={!!busy || !name.trim() || (!!source && source.revision !== source.latest_revision)} onClick={() => void saveTemplate()}>{source ? '保存模板新版本' : '保存为模板'}</Button>
      {source && <Button variant="outline" disabled={!!busy || !name.trim()} onClick={() => void saveTemplate(true)}>另存为新模板</Button>}
      <span>{dirty ? '版式有未保存修改' : source ? '模板已保存' : '可直接设计，无需先选产品'}</span>
    </div>
    <p className="muted">数据卡片和净值图随所选产品更新；普通文字、图片保持原样。复制旧周报时，请将需要随产品变化的文字改用绑定字段。</p>
    {error && <p role="alert" className="wc-error">{error}</p>}{message && <p role="status" className="wr-message">{message}</p>}
    <details className="wr-preview-choice"><summary>可选 · 选择产品查看实际效果</summary><div className="wr-create">
      <label>预览产品<select aria-label="预览产品" value={productId} disabled={!!busy} onChange={e => { setProductId(e.target.value); setShareId(''); }}><option value="">不绑定，显示占位内容</option>{activeProducts.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
      <label>预览份额<select aria-label="预览份额" value={shareId} disabled={!!busy} onChange={e => setShareId(e.target.value)}><option value="">选择份额</option>{product?.shares.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
      <label>报告日期<input aria-label="设计报告日期" type="date" value={date} disabled={!!busy} onChange={e => setDate(e.target.value)} /></label>
    </div></details>
    <p role="status">{previewLoading ? '正在加载产品数据…' : snapshot ? `实际数据预览：${snapshot.product.name} · ${snapshot.product.share_label} · 净值截至 ${snapshot.nav_date || '暂无'}` : '版式占位预览 · 尚未绑定产品，不显示示例收益数字'}</p>
    {previewError && <p role="alert">{previewError}</p>}
    <div className="wr-actions"><Button variant="outline" disabled={!!busy} onClick={() => inspectMetric()}>指标管理 / 数据核对</Button></div>
    <CanvasEditor metricDefinitions={metricDefinitions} onInspectMetric={inspectMetric} key={editorKey} layout={canvas} report={preview} editable={!busy} onChange={setCanvas} />
    <section className="wr-batch"><h3>2 · 选择产品，生成周报</h3><p>明确勾选产品份额（最多50份）。先检查实际数据和文字溢出，再生成独立周报。</p>
      <div className="wr-create"><label>筛选产品<input aria-label="筛选报表产品" value={search} disabled={!!busy} onChange={e => setSearch(e.target.value)} /></label><label>报告日期<input aria-label="批量报告日期" type="date" value={date} disabled={!!busy} onChange={e => setDate(e.target.value)} /></label></div>
      <div className="wr-targets">{targets.filter(t => t.label.toLowerCase().includes(search.toLowerCase())).map(t => <label key={t.share_id}><input type="checkbox" disabled={!!busy || (!selected.includes(t.share_id) && selected.length >= 50)} checked={selected.includes(t.share_id)} onChange={e => setSelected(s => e.target.checked ? [...s, t.share_id] : s.filter(v => v !== t.share_id))} />{t.label}</label>)}</div>
      <div className="wr-actions"><span>已选 {selected.length} 份</span><Button disabled={!!busy || !selected.length || !date || !canvas.nodes.length} onClick={() => void inspectBatch()}>检查所选产品</Button>
        <Button disabled={!!busy || !batchCurrent || !batch?.items.some(i => !i.draft && i.checked && !i.overflow)} onClick={() => void generate()}>生成周报 / 重试失败项</Button>
        {canDownload && (['pdf', 'png', 'jpg'] as const).map(kind => <Button key={kind} variant="outline" disabled={!!busy || !batch?.items.some(i => i.draft)} onClick={() => void exportBatch(kind)}>打包 {kind.toUpperCase()}</Button>)}
      </div>
      {batch && !batchCurrent && <p className="wr-notice">版式、日期、所选产品或指标数据已变化，请重新检查后生成。下方结果属于上一次检查的批次。</p>}
      {batch && <div className="wr-batch-results">{batch.items.map(item => <article key={item.share_id}><strong>{item.label}</strong><span>{item.exported ? '已导出' : item.draft ? '已生成' : item.checked && !item.overflow ? '版式检查通过' : '待处理'}</span>
        {item.error && <p role="alert">{item.error}</p>}
        <details><summary>数据提示 · {(item.draft?.snapshot || item.snapshot)?.warnings?.length || 0} 项</summary>{(item.draft?.snapshot || item.snapshot)?.warnings?.map(w => <p key={w}>{w}</p>)}</details>
        <button disabled={!!busy || !item.snapshot} onClick={() => { setProductId(item.product_id); setShareId(item.share_id); }}>预览此产品</button>
        {item.draft && <button disabled={!!busy} onClick={() => { if (mayLeave()) onOpen(item.draft!); }}>打开周报编辑</button>}
        {canDownload && item.exported && <button disabled={!!busy} onClick={() => void run('正在下载', async () => downloadFile(item.exported!.files.pdf, '周报.pdf'))}>下载此份 PDF</button>}
      </article>)}</div>}
    </section>
  </section>;
}
