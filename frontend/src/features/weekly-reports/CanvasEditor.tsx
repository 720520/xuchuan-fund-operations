import { useEffect, useRef, useState } from 'react';
import type { PreviewSnapshot } from './types';
import { CanvasDocument } from './CanvasDocument';
import { createReportId, bindings, canvasContentHeight, fitNode, makeNode, type CanvasLayout, type CanvasNode, type NodeKind } from './canvas-model';
import './canvas-editor.css';
import { ensureReportFonts } from './report-fonts';
const names = { text: '文字', shape: '形状', image: '图片', metric: '数据卡片', chart: '净值图' };
export function CanvasEditor({ layout, report, editable, onChange }: { layout: CanvasLayout; report: PreviewSnapshot; editable: boolean; onChange: (layout: CanvasLayout) => void }) {
  const [selected, setSelected] = useState<string | null>(null), [editing, setEditing] = useState<string | null>(null), [text, setText] = useState('');
  const [fontStatus, setFontStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [past, setPast] = useState<CanvasLayout[]>([]), [future, setFuture] = useState<CanvasLayout[]>([]);
  const [zoom, setZoom] = useState('fit'), [width, setWidth] = useState(600), [expanded, setExpanded] = useState(false), [error, setError] = useState(''), [overflow, setOverflow] = useState(0);
  const viewport = useRef<HTMLDivElement>(null), surface = useRef<HTMLDivElement>(null), upload = useRef<HTMLInputElement>(null);
  const current = useRef(layout); current.current = layout;
  const emit = useRef(onChange); emit.current = onChange;
  const canEdit = useRef(editable); canEdit.current = editable;
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const drag = useRef<{ id: string; x: number; y: number; node: CanvasNode; before: CanvasLayout; corner: string; scale: number } | null>(null);
  const node = layout.nodes.find(n => n.id === selected);
  const contentHeight = canvasContentHeight(layout);
  const scale = zoom === 'fit' ? Math.min(1, Math.max(.15, (width - 40) / 1280)) : Number(zoom);
  useEffect(() => {
    const observer = new ResizeObserver(entries => setWidth(entries[0].contentRect.width));
    if (viewport.current) observer.observe(viewport.current);
    return () => observer.disconnect();
  }, []);
  function loadFonts() {
    setFontStatus('loading');
    void ensureReportFonts().then(() => { if (mounted.current) setFontStatus('ready'); }, () => { if (mounted.current) setFontStatus('error'); });
  }
  useEffect(loadFonts, []);
  useEffect(() => {
    if (fontStatus !== 'ready') return;
    const frame = requestAnimationFrame(() => setOverflow([...surface.current?.querySelectorAll<HTMLElement>('[data-canvas-text]') || []].filter(e => e.scrollHeight > (e.parentElement?.clientHeight || 0) + 2 || e.scrollWidth > e.clientWidth + 2).length));
    return () => cancelAnimationFrame(frame);
  }, [layout, fontStatus]);
  function remember(before: CanvasLayout) { setPast(p => [...p.slice(-39), before]); setFuture([]); }
  function commit(next: CanvasLayout) {
    if (!canEdit.current || !mounted.current || JSON.stringify(next) === JSON.stringify(current.current)) return;
    remember(current.current); emit.current(next);
  }
  function update(patch: Partial<CanvasNode>) {
    if (!node || !editable || (node.locked && patch.locked !== false)) return;
    commit({ ...layout, nodes: layout.nodes.map(n => n.id === node.id ? fitNode(n, patch, contentHeight) : n) });
  }
  function toggleSourceFooter(show: boolean) {
    if (show && layout.nodes.some(n => n.y + n.height > layout.height - 110 + .01)) {
      setError('底部已有元素，请先将元素移至 Y＋高度不超过1700的位置，再显示来源说明。');
      return;
    }
    setError('');
    commit({ ...layout, show_source_footer: show });
  }
  function undo() { if (!editable || !past.length) return; setFuture(f => [layout, ...f]); onChange(past[past.length - 1]); setPast(p => p.slice(0, -1)); setEditing(null); }
  function redo() { if (!editable || !future.length) return; setPast(p => [...p, layout]); onChange(future[0]); setFuture(f => f.slice(1)); setEditing(null); }
  function add(kind: NodeKind, patch: Partial<CanvasNode> = {}) {
    if (!canEdit.current || !mounted.current) return;
    const base = current.current;
    if (base.nodes.length >= 60) { setError('单页最多60个元素，请先删除不需要的元素。'); return; }
    const n = makeNode(kind, patch); commit({ ...base, nodes: [...base.nodes, n] }); setSelected(n.id); setError('');
  }
  function remove() { if (node && !node.locked) { commit({ ...layout, nodes: layout.nodes.filter(n => n.id !== node.id) }); setSelected(null); } }
  function layer(step: number) {
    if (!node || node.locked) return;
    const nodes = [...layout.nodes], i = nodes.findIndex(n => n.id === node.id), j = i + step;
    if (j >= 0 && j < nodes.length) { [nodes[i], nodes[j]] = [nodes[j], nodes[i]]; commit({ ...layout, nodes }); }
  }
  function start(e: React.PointerEvent, n: CanvasNode, corner = '') {
    if (editing) return;
    e.stopPropagation(); setSelected(n.id); surface.current?.focus({ preventScroll: true });
    if (!editable || n.locked || e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { id: n.id, x: e.clientX, y: e.clientY, node: n, before: layout, corner, scale };
  }
  function move(e: React.PointerEvent) {
    const d = drag.current; if (!d || !editable) return;
    const dx = (e.clientX - d.x) / d.scale, dy = (e.clientY - d.y) / d.scale;
    let patch: Partial<CanvasNode>;
    if (!d.corner) patch = { x: d.node.x + dx, y: d.node.y + dy };
    else {
      const minW = d.node.kind === 'chart' ? 320 : 40, minH = d.node.kind === 'chart' ? 200 : 30;
      const left = d.corner.includes('w') ? Math.max(0, Math.min(d.node.x + d.node.width - minW, d.node.x + dx)) : d.node.x;
      const top = d.corner.includes('n') ? Math.max(0, Math.min(d.node.y + d.node.height - minH, d.node.y + dy)) : d.node.y;
      const right = d.corner.includes('e') ? Math.min(1280, Math.max(left + minW, d.node.x + d.node.width + dx)) : d.node.x + d.node.width;
      const bottom = d.corner.includes('s') ? Math.min(contentHeight, Math.max(top + minH, d.node.y + d.node.height + dy)) : d.node.y + d.node.height;
      patch = { x: left, y: top, width: right - left, height: bottom - top };
    }
    onChange({ ...current.current, nodes: current.current.nodes.map(n => n.id === d.id ? fitNode(d.node, patch, contentHeight) : n) });
  }
  function end(cancel = false) {
    const d = drag.current; if (!d) return;
    drag.current = null;
    if (cancel) onChange(d.before);
    else if (JSON.stringify(current.current) !== JSON.stringify(d.before)) remember(d.before);
  }
  async function importImage(file?: File) {
    if (!file) return;
    try {
      if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type) || file.size > 10000000) throw new Error('请选择10MB以内的PNG、JPG或WebP图片。');
      const data = await new Promise<string>((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(String(reader.result)); reader.onerror = reject; reader.readAsDataURL(file); });
      const img = new Image(); img.src = data; await img.decode();
      if (img.naturalWidth * img.naturalHeight > 40000000) throw new Error('图片分辨率过大，请先缩小。');
      const ratio = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight));
      const canvas = document.createElement('canvas'); canvas.width = Math.max(1, Math.round(img.naturalWidth * ratio)); canvas.height = Math.max(1, Math.round(img.naturalHeight * ratio));
      canvas.getContext('2d')!.drawImage(img, 0, 0, canvas.width, canvas.height);
      const src = canvas.toDataURL('image/png');
      if (src.length > 1600000 || src.length + current.current.nodes.reduce((s, n) => s + n.src.length, 0) > 3000000) throw new Error('图片数据过大，请压缩图片后上传。');
      add('image', { src, width: 300, height: Math.max(40, Math.min(500, 300 * canvas.height / canvas.width)), text: file.name.slice(0, 200) });
    } catch (e) { setError(e instanceof Error ? e.message : '图片读取失败'); }
    finally { if (upload.current) upload.current.value = ''; }
  }
  const numberField = (label: string, key: 'x' | 'y' | 'width' | 'height' | 'font_size' | 'border_width' | 'radius', min: number, max: number) => <label>{label}<input aria-label={`元素${label}`} type="number" min={min} max={max} step={1} value={node![key]} onChange={e => { if (e.target.value !== '' && Number.isFinite(e.target.valueAsNumber)) update({ [key]: Math.max(min, Math.min(max, e.target.valueAsNumber)) }); }} /></label>;
  return <div className={`wc-editor${expanded ? ' wc-expanded' : ''}`}>
    <div className="wc-toolbar"><strong>单页画布</strong><button disabled={!editable} onClick={() => add('text')}>＋文字</button><button disabled={!editable} onClick={() => add('shape')}>＋矩形</button><button disabled={!editable} onClick={() => add('shape', { width: 150, height: 150, radius: 640 })}>＋圆形</button><button disabled={!editable} onClick={() => upload.current?.click()}>＋图片 / Logo</button><input ref={upload} hidden type="file" accept="image/png,image/jpeg,image/webp" onChange={e => void importImage(e.target.files?.[0])} /><button disabled={!editable} onClick={() => add('metric')}>＋数据卡片</button><button disabled={!editable} onClick={() => add('chart', { color: '#3f70ba' })}>＋净值图</button><button disabled={!editable || !past.length} onClick={undo}>撤销</button><button disabled={!editable || !future.length} onClick={redo}>重做</button><select aria-label="画布缩放" value={zoom} onChange={e => setZoom(e.target.value)}><option value="fit">适应宽度</option><option value="0.5">50%</option><option value="0.75">75%</option><option value="1">100%</option></select><button onClick={() => setExpanded(!expanded)}>{expanded ? '收起编辑区' : '展开编辑区'}</button></div>
    <div className="wc-help">点击选中 · 双击文字编辑 · 拖动移动 · 四角缩放 · 方向键微调（Shift加速） · Ctrl/Cmd Z撤销 · Delete删除。</div>
    {fontStatus === 'loading' && <div className="wc-help" role="status">正在加载报告字体，当前可继续编辑…</div>}
    {fontStatus === 'error' && <div role="alert" className="wc-error">报告字体暂未加载，当前使用备用字体；编辑内容会保留。<button onClick={loadFonts}>重试字体加载</button></div>}
    {error && <div role="alert" className="wc-error">{error}</div>}{overflow > 0 && <div role="alert" className="wc-error">{overflow}个文字/数据元素内容超出边框，请增大尺寸或缩小字号后导出。</div>}
    <div className="wc-workarea"><div className="wc-viewport" ref={viewport}><div className="wc-scaled" style={{ width: 1280 * scale, height: 1810 * scale }}><div ref={surface} className="wc-surface" tabIndex={0} aria-label="周报编辑画布" style={{ width: 1280, transform: `scale(${scale})`, transformOrigin: 'top left' }} onKeyDown={e => {
      if ((e.target as HTMLElement).matches('input,textarea,select')) return;
      if (e.key === 'Escape') { end(true); setEditing(null); setSelected(null); setExpanded(false); }
      if (!editable) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') { e.preventDefault(); e.shiftKey ? redo() : undo(); }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') { e.preventDefault(); redo(); }
      else if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); remove(); }
      else if (node && !node.locked && ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.key)) { e.preventDefault(); const d = e.shiftKey ? 10 : 1; update({ x: node.x + (e.key === 'ArrowLeft' ? -d : e.key === 'ArrowRight' ? d : 0), y: node.y + (e.key === 'ArrowUp' ? -d : e.key === 'ArrowDown' ? d : 0) }); }
    }}><CanvasDocument layout={layout} report={report}>
      <div className="wc-interactions" onPointerDown={() => { if (!editing) setSelected(null); }}>
        {layout.nodes.map(n => <div key={n.id} data-canvas-hit={n.id} aria-label={`${names[n.kind]}：${n.text.slice(0, 30) || bindings[n.binding]}`} className={`wc-hit${selected === n.id ? ' selected' : ''}${n.locked ? ' locked' : ''}`} style={{ left: n.x, top: n.y, width: n.width, height: n.height }} onPointerDown={e => start(e, n)} onPointerMove={move} onPointerUp={() => end()} onPointerCancel={() => end(true)} onLostPointerCapture={() => end()} onDoubleClick={e => { if (editable && !n.locked && n.kind === 'text') { e.stopPropagation(); setSelected(n.id); setText(n.text); setEditing(n.id); } }}>
          {selected === n.id && <span className="wc-selection-label">{names[n.kind]}{n.locked ? ' · 已锁定' : ''}</span>}
          {selected === n.id && editable && !n.locked && !editing && ['nw', 'ne', 'sw', 'se'].map(corner => <span key={corner} data-resize={corner} className={`wc-handle ${corner}`} onPointerDown={e => start(e, n, corner)} />)}
          {editing === n.id && <textarea aria-label="画布文字编辑" autoFocus maxLength={8000} value={text} style={{ fontSize: n.font_size, fontWeight: n.bold ? 700 : 400, color: n.color, textAlign: n.align, background: n.transparent ? '#ffffff' : n.fill }} onPointerDown={e => e.stopPropagation()} onChange={e => setText(e.target.value)} onKeyDown={e => { if (e.key === 'Escape') { e.stopPropagation(); setEditing(null); } if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') e.currentTarget.blur(); }} onBlur={() => { if (editing === n.id) { update({ text }); setEditing(null); } }} />}
        </div>)}
      </div>
    </CanvasDocument></div></div></div>
    <aside className="wc-properties"><label>页面背景<input type="color" disabled={!editable} value={layout.background} onChange={e => commit({ ...layout, background: e.target.value })} /></label>
      <label className="wc-checkbox"><input type="checkbox" disabled={!editable} checked={layout.show_source_footer !== false} onChange={e => toggleSourceFooter(e.target.checked)} />显示底部来源说明</label>
      <h3>{node ? `${names[node.kind]}属性` : '选择一个元素'}</h3>
      {node && <><button disabled={!editable} onClick={() => update({ locked: !node.locked })}>{node.locked ? '解锁元素' : '锁定元素'}</button><fieldset disabled={!editable || node.locked}>
        <div className="wc-grid">{numberField('X', 'x', 0, 1240)}{numberField('Y', 'y', 0, contentHeight - node.height)}{numberField('宽度', 'width', node.kind === 'chart' ? 320 : 40, 1280)}{numberField('高度', 'height', node.kind === 'chart' ? 200 : 30, contentHeight)}</div>
        {(node.kind === 'text' || node.kind === 'chart') && <label>{node.kind === 'chart' ? '图表标题' : '文字内容'}<textarea aria-label="元素文字内容" rows={4} maxLength={8000} value={node.text} onChange={e => update({ text: e.target.value })} /></label>}
        {node.kind === 'metric' && <label>绑定字段<select aria-label="绑定字段" value={node.binding} onChange={e => update({ binding: e.target.value as CanvasNode['binding'] })}>{Object.entries(bindings).map(([key, label]) => <option value={key} key={key}>{label}</option>)}</select><small>数值来自所选份额的冻结快照。</small></label>}
        {node.kind === 'metric' && <label className="wc-checkbox"><input type="checkbox" checked={node.show_label !== false} onChange={e => update({ show_label: e.target.checked })} />显示字段名称</label>}
        {['text', 'metric', 'chart'].includes(node.kind) && <>{numberField('字号', 'font_size', 12, 96)}<label>字重<select aria-label="字重" value={node.bold ? 'bold' : 'normal'} onChange={e => update({ bold: e.target.value === 'bold' })}><option value="normal">常规</option><option value="bold">加粗</option></select></label><label>对齐<select aria-label="文字对齐" value={node.align} onChange={e => update({ align: e.target.value as CanvasNode['align'] })}><option value="left">左对齐</option><option value="center">居中</option><option value="right">右对齐</option></select></label><label>{node.kind === 'chart' ? '标题 / 曲线颜色' : '文字颜色'}<input aria-label="元素颜色" type="color" value={node.color} onChange={e => update({ color: e.target.value })} /></label></>}
        <label className="wc-checkbox"><input type="checkbox" checked={node.transparent} onChange={e => update({ transparent: e.target.checked })} />透明背景</label><label>填充颜色<input aria-label="填充颜色" type="color" value={node.fill} onChange={e => update({ fill: e.target.value, transparent: false })} /></label>
        <div className="wc-grid">{numberField('边框宽度', 'border_width', 0, 12)}{numberField('圆角', 'radius', 0, 640)}</div><label>边框颜色<input type="color" value={node.border_color} onChange={e => update({ border_color: e.target.value })} /></label>
        <div className="wc-buttons"><button onClick={() => layer(1)}>上移一层</button><button onClick={() => layer(-1)}>下移一层</button><button onClick={() => add(node.kind, { ...fitNode(node, { x: node.x + 20, y: node.y + 20 }, contentHeight), id: createReportId() })}>复制元素</button><button onClick={remove}>删除元素</button></div>
      </fieldset></>}
      <h3>图层 · {layout.nodes.length}/60</h3><div className="wc-layers">{[...layout.nodes].reverse().map(n => <button key={n.id} className={n.id === selected ? 'active' : ''} onClick={() => { setEditing(null); setSelected(n.id); }}>{n.locked ? '🔒 ' : ''}{names[n.kind]} · {n.text.slice(0, 20) || (n.kind === 'metric' ? bindings[n.binding] : n.id.slice(0, 8))}</button>)}</div>
    </aside></div>
  </div>;
}
