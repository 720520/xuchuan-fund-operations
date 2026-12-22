import { useEffect, useRef, useState } from 'react';
import { api, post, downloadFile, useResource, type Product } from '../../api';
import { Button } from '../../components/ui/button';
import type { DisplayValue } from './types';
import { MetricEvidence } from './MetricEvidence';
import { metricStatus, type MetricDefinition, type MetricScope } from './metric-types';

export function MetricWorkbench({ managerId, products, scope, canWrite, canDownload, onClose, onChanged }: {
  managerId: string; products: Product[]; scope: MetricScope; canWrite: boolean; canDownload: boolean; onClose: () => void; onChanged: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current!; element.showModal();
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => { element.close(); document.body.style.overflow = previousOverflow; };
  }, []);
  const [revision, setRevision] = useState(0), [busy, setBusy] = useState(''), [error, setError] = useState(''), [message, setMessage] = useState('');
  const catalog = useResource<{ items: MetricDefinition[] }>(`/managers/${managerId}/report-metric-definitions`, revision);
  const [productId, setProductId] = useState(scope.product_id || ''), [shareId, setShareId] = useState(scope.share_id || '');
  const [date, setDate] = useState(scope.report_date || new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' }).format(new Date()));
  const [key, setKey] = useState(scope.key || 'unit_nav');
  const [values, setValues] = useState<Record<string, DisplayValue>>({}), [loading, setLoading] = useState(false);
  const [value, setValue] = useState(''), [sourceNote, setSourceNote] = useState(''), [reviewNote, setReviewNote] = useState(''), [formDirty, setFormDirty] = useState(false);
  const [name, setName] = useState(''), [unit, setUnit] = useState(''), [decimals, setDecimals] = useState(2), [description, setDescription] = useState('');
  const [history, setHistory] = useState<{ total: number; items: { revision: number; kind: string; payload: { value?: string; source_note?: string; note?: string }; by: string; at: string }[] }>({ total: 0, items: [] });
  const [historyOffset, setHistoryOffset] = useState(0);
  const product = products.find(p => p.id === productId), definition = catalog.data?.items.find(d => d.key === key), current = values[key];
  const pendingInput = formDirty || !!name || !!description || !!unit;
  function mayDiscard() { return !busy && (!pendingInput || window.confirm('有未提交的指标内容，确定放弃吗？')); }
  function changeScope(action: () => void) { if (mayDiscard()) { setFormDirty(false); setName(''); setUnit(''); setDescription(''); setError(''); setMessage(''); setHistoryOffset(0); action(); } }
  useEffect(() => {
    const before = (e: BeforeUnloadEvent) => { if (pendingInput || busy) { e.preventDefault(); e.returnValue = ''; } };
    const leave = (e: Event) => { if (busy || (pendingInput && !window.confirm('指标内容尚未提交，确定离开吗？'))) e.preventDefault(); };
    window.addEventListener('beforeunload', before); window.addEventListener('weekly-report-before-leave', leave);
    return () => { window.removeEventListener('beforeunload', before); window.removeEventListener('weekly-report-before-leave', leave); };
  }, [pendingInput, busy]);
  useEffect(() => {
    let active = true; setValues({}); setHistory({ total: 0, items: [] });
    if (!productId || !shareId || !date) { setLoading(false); return; }
    setLoading(true);
    api<{ metrics: Record<string, DisplayValue> }>(`/products/${productId}/report-metrics?share_id=${encodeURIComponent(shareId)}&report_date=${encodeURIComponent(date)}`).then(
      response => { if (active) setValues(response.metrics); }, e => { if (active) setError(e.message); }
    ).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [productId, shareId, date, revision]);
  useEffect(() => { setValue(current?.candidate_raw || ''); setSourceNote(current?.source?.note || ''); setReviewNote(''); }, [key, current]);
  useEffect(() => {
    let active = true; setHistory({ total: 0, items: [] });
    if (!current || !productId || !shareId || !date) return;
    api<typeof history>(`/products/${productId}/report-metrics/${key}/history?share_id=${encodeURIComponent(shareId)}&report_date=${encodeURIComponent(date)}&offset=${historyOffset}`).then(
      result => { if (active) setHistory(result); }, e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [key, current, productId, shareId, date, historyOffset]);
  async function run(label: string, fn: () => Promise<void>) {
    setBusy(label); setError(''); setMessage('');
    try { await fn(); } catch (e) { setError((e as Error).message); } finally { setBusy(''); }
  }
  function updated() { setFormDirty(false); setHistoryOffset(0); setRevision(r => r + 1); onChanged(); }
  async function submit() {
    if (!current) return;
    await run('正在提交数值', async () => {
      await post(`/products/${productId}/report-metrics/${key}/value`, { share_id: shareId, report_date: date, revision: current.cell_revision || 0, value, source_note: sourceNote });
      updated(); setMessage('数值已提交，待核对通过后进入新报告。已有报告需更新数据并保存新版本。');
    });
  }
  async function review(decision: 'verified' | 'rejected') {
    if (!current) return;
    await run('正在记录核对结果', async () => {
      await post(`/products/${productId}/report-metrics/${key}/review`, { share_id: shareId, report_date: date, revision: current.cell_revision || 0, fingerprint: current.fingerprint, decision, note: reviewNote });
      updated(); setMessage(decision === 'verified' ? '已核对。已有周报请更新数据并保存新版本；历史版本保持原样。' : '已退回，原因和操作人已留存。');
    });
  }
  return <dialog ref={dialog} className="wr-metric-overlay" aria-label="指标管理与数据核对" onCancel={e => { e.preventDefault(); if (mayDiscard()) onClose(); }}><section className="wr-metric-workbench">
    <header><div><h2>指标管理与数据核对</h2><p>按产品、份额和报告日期核对。这里显示最新来源，已有周报仍使用保存时的版本。</p></div><Button variant="outline" disabled={!!busy} onClick={() => { if (mayDiscard()) onClose(); }}>关闭指标面板</Button></header>
    {canWrite && <details><summary>新增人工维护指标</summary><div className="wr-metric-form">
      <label>指标名称<input aria-label="新增指标名称" maxLength={80} value={name} disabled={!!busy} onChange={e => setName(e.target.value)} /></label>
      <label>展示单位<input aria-label="新增指标单位" maxLength={12} placeholder="例如 万元、%、户" value={unit} disabled={!!busy} onChange={e => setUnit(e.target.value)} /></label>
      <label>小数位数<input aria-label="指标小数位数" type="number" min={0} max={8} value={decimals} disabled={!!busy} onChange={e => setDecimals(Number(e.target.value))} /></label>
      <label>指标口径<textarea aria-label="新增指标口径" value={description} maxLength={1000} disabled={!!busy} onChange={e => setDescription(e.target.value)} /></label>
      <p>按填写的单位直接录入数值，例如单位为%时，12.5显示为12.50%。定义创建后固定，口径修订请新增指标，避免混用历史数据。</p>
      <Button disabled={!!busy || formDirty || !name.trim() || !description.trim()} onClick={() => void run('正在创建指标', async () => {
        const created = await post<MetricDefinition>(`/managers/${managerId}/report-metric-definitions`, { name, unit, decimals, description });
        setName(''); setUnit(''); setDescription(''); setKey(created.key); updated(); setMessage('指标已创建，可录入数值，或在画布数据卡片中选择绑定。');
      })}>创建指标</Button>
    </div></details>}
    <div className="wr-metric-form wr-metric-scope">
      <label>产品<select aria-label="指标产品" value={productId} disabled={!!busy} onChange={e => changeScope(() => { setProductId(e.target.value); setShareId(''); })}><option value="">选择产品</option>{products.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
      <label>报告份额<select aria-label="指标份额" value={shareId} disabled={!!busy} onChange={e => changeScope(() => setShareId(e.target.value))}><option value="">选择份额</option>{product?.shares.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
      <label>报告日期<input aria-label="指标报告日期" type="date" value={date} disabled={!!busy} onChange={e => changeScope(() => setDate(e.target.value))} /></label>
      <label>指标<select aria-label="核对指标" value={key} disabled={!!busy || catalog.loading} onChange={e => changeScope(() => setKey(e.target.value))}>{catalog.data?.items.map(d => <option key={d.key} value={d.key}>{d.name} · {{ source: '来源字段', manual: '人工维护', calculated: '计算指标' }[d.kind]}</option>)}</select></label>
    </div>
    {catalog.loading && <p role="status">正在加载指标目录…</p>}
    {(error || catalog.error) && <p role="alert" className="wc-error">{error || catalog.error}</p>}{message && <p role="status" className="wr-message">{message}</p>}
    {definition && <p className="wr-metric-definition">{definition.description}</p>}
    {loading ? <p role="status">正在读取最新来源…</p> : current ? <>
      <div className="wr-metric-value"><strong>{definition?.name}</strong><span>{current.candidate_display || '—'}</span><small>{metricStatus[current.review_status || ''] || '尚无核对信息'} · 报告展示：{current.display}</small></div>
      <MetricEvidence value={current} />
      {canDownload && current.source?.document_id && <Button variant="outline" disabled={!!busy} onClick={() => void run('正在下载来源文件', async () => downloadFile(`/documents/${current.source!.document_id}/download`, '指标来源文件'))}>下载来源原件</Button>}
      {definition?.kind === 'manual' && canWrite && <div className="wr-metric-form">
        <label>待核对数值（{definition.unit || '无单位'}）<input aria-label="指标录入数值" inputMode="decimal" value={value} maxLength={80} disabled={!!busy} onChange={e => { setValue(e.target.value); setFormDirty(true); }} /></label>
        <label>来源与依据<textarea aria-label="指标录入依据" rows={3} maxLength={2000} value={sourceNote} disabled={!!busy} onChange={e => { setSourceNote(e.target.value); setFormDirty(true); }} /></label>
        <Button disabled={!!busy || !value.trim() || !sourceNote.trim()} onClick={() => void submit()}>提交待核对数值</Button>
      </div>}
      {canWrite && current.can_review && <div className="wr-metric-form">
        <label>核对依据／退回原因<textarea aria-label="指标核对意见" rows={3} maxLength={2000} value={reviewNote} disabled={!!busy} onChange={e => { setReviewNote(e.target.value); setFormDirty(true); }} /></label>
        <p>核对的是上方已提交的数值及来源版本；未提交的录入修改不会生效。</p>
        <div className="wr-actions"><Button disabled={!!busy || !reviewNote.trim() || value !== (current.candidate_raw || '') || sourceNote !== (current.source?.note || '')} onClick={() => void review('verified')}>核对通过</Button><Button variant="outline" disabled={!!busy || !reviewNote.trim() || value !== (current.candidate_raw || '') || sourceNote !== (current.source?.note || '')} onClick={() => void review('rejected')}>退回修正</Button></div>
      </div>}
      <details><summary>录入与核对历史 · {history.total} 条</summary>{history.items.map(event => <article className="wr-metric-history" key={event.revision}><strong>V{event.revision} · {({ submitted: '提交数值', verified: '核对通过', rejected: '退回修正' } as Record<string, string>)[event.kind] || event.kind}</strong><p>{event.by} · {new Date(event.at).toLocaleString('zh-CN')}</p><p>{event.payload.value ? `录入值：${event.payload.value}` : ''} {event.payload.source_note || event.payload.note}</p></article>)}<div className="wr-actions"><button disabled={!!busy || historyOffset === 0} onClick={() => setHistoryOffset(v => v - 20)}>上一页记录</button><button disabled={!!busy || historyOffset + 20 >= history.total} onClick={() => setHistoryOffset(v => v + 20)}>下一页记录</button></div></details>
    </> : <p>选择产品、份额和报告日期后查看数值；也可先创建人工指标。</p>}
    <footer><Button variant="outline" disabled={!!busy || loading} onClick={() => changeScope(() => setRevision(v => v + 1))}>刷新最新数据</Button>{busy && <span role="status">{busy}…</span>}</footer>
  </section></dialog>;
}
