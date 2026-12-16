import type { CSSProperties } from 'react';
import { CartesianGrid, Line, LineChart, XAxis, YAxis } from 'recharts';
import type { PreviewSnapshot } from './types';
import { bindings, type CanvasNode, type CanvasLayout } from './canvas-model';
import './canvas.css';
export function nodeStyle(node: CanvasNode): CSSProperties {
  return { position: 'absolute', left: node.x, top: node.y, width: node.width, height: node.height,
    fontSize: node.font_size, fontWeight: node.bold ? 700 : 400, color: node.color, textAlign: node.align,
    background: node.transparent ? 'transparent' : node.fill, border: `${node.border_width}px solid ${node.border_color}`, borderRadius: node.radius };
}
export function CanvasNodeContent({ node, report }: { node: CanvasNode; report: PreviewSnapshot }) {
  if (node.kind === 'image') return <img src={node.src} alt={node.text || '报告图片'} draggable={false} />;
  if (node.kind === 'shape') return null;
  if (node.kind === 'text') return <div className="wc-text" data-canvas-text>{node.text}</div>;
  if (node.kind === 'metric') {
    const fields: Record<string, string> = { product_name: report.product.name, report_date: report.report_date,
      product_code: report.product.code, share_label: report.product.share_label, inception_date: report.product.inception_date,
      manager_name: report.brand_name || '待补充', strategy_text: report.strategy_text || '待补充',
      terms_text: report.terms.map(t => `${t.left_label}：${t.left_value}    ${t.right_label}：${t.right_value}`).join('\n') };
    const value = report.data_status === 'layout_demo' ? `〔${bindings[node.binding]}〕` : fields[node.binding] ?? report.metrics[node.binding]?.display ?? '待核定';
    return <div className={`wc-metric${["report_date", "product_name"].includes(node.binding) ? " wc-metric-inline" : ""}`} data-canvas-text>{node.show_label !== false && <small>{bindings[node.binding]}</small>}<div style={{ whiteSpace: 'pre-wrap' }}>{value}</div></div>;
  }
  const data = report.chart_points.map(p => ({ date: p.date, value: p.value === null ? null : Number(p.value) }));
  const values = data.filter(p => p.value !== null);
  const width = node.width - node.border_width * 2 - 24, height = node.height - node.border_width * 2 - 100;
  const count = Math.max(2, Math.floor(width / 190));
  const ticks = data.length ? [...new Set(Array.from({ length: count }, (_, i) => data[Math.round(i * (data.length - 1) / (count - 1))].date))] : [];
  return <div className="wc-chart"><div className="wc-chart-title">{node.text || '累计净值'}</div>{values.length ? <LineChart width={width} height={height} data={data} margin={{ top: 8, right: 48, bottom: 5, left: 0 }}>
    <CartesianGrid stroke="#e5e9ee" vertical={false} /><XAxis dataKey="date" ticks={ticks} interval={0} tick={{ fontSize: 13, fill: '#667184' }} tickLine={false} /><YAxis domain={['auto', 'auto']} width={65} tick={{ fontSize: 14, fill: '#667184' }} tickFormatter={v => Number(v).toFixed(2)} axisLine={false} tickLine={false} />
    <Line dataKey="value" type="linear" stroke={node.color} strokeWidth={3} dot={values.length === 1} isAnimationActive={false} />
  </LineChart> : <div className="wc-no-data" style={{ height }}>{report.data_status === 'layout_demo' ? '净值图占位 · 选择产品后显示实际曲线' : '暂无可用累计净值'}</div>}<small className="wc-chart-note">来源净值 · 非复权收益曲线 · 缺失值保留断点</small></div>;
}
export function CanvasDocument({ layout, report, children }: { layout: CanvasLayout; report: PreviewSnapshot; children?: React.ReactNode }) {
  return <article className="wc-page" data-report-root style={{ width: layout.width, height: layout.height, background: layout.background }}>
    {layout.nodes.map(node => <div key={node.id} data-canvas-node={node.id} className="wc-node" style={nodeStyle(node)}><CanvasNodeContent node={node} report={report} /></div>)}
    {layout.show_source_footer !== false && <footer className="wc-source"><strong>内部核对草稿 · 收益指标及编辑文案未经核定</strong><div>{report.product.name} · {report.product.code} · {report.product.share_label} · 报告日期 {report.report_date} · 净值截至 {report.nav_date || '暂无'}</div><small>来源净值按保存版本冻结；不构成正式产品业绩材料。草稿 V{report.saved_revision || '待保存'}</small></footer>}
    {children}
  </article>;
}
