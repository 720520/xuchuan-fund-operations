import type { CSSProperties } from 'react';
import { CartesianGrid, Line, LineChart, XAxis, YAxis } from 'recharts';
import type { PreviewSnapshot } from './types';
import { number } from '../../format';
import { bindings, coveredCells, type GridCell, type CanvasNode, type CanvasLayout } from './canvas-model';
import './canvas.css';
export function nodeStyle(node: CanvasNode): CSSProperties {
  const shapes={rect:undefined,triangle:'polygon(50% 0,100% 100%,0 100%)',trapezoid:'polygon(15% 0,85% 0,100% 100%,0 100%)',slant:'polygon(15% 0,100% 0,100% 100%,0 100%)',line:'inset(46% 0)'};
  return { position: 'absolute',clipPath:node.kind==='shape'?shapes[node.shape||'rect']:undefined,letterSpacing:node.letter_spacing, left: node.x, top: node.y, width: node.width, height: node.height,
    fontSize: node.font_size, fontWeight: node.bold ? 700 : 400, color: node.color, textAlign: node.align,
    background: node.transparent ? 'transparent' : node.fill, border: `${node.border_width}px solid ${node.border_color}`, borderRadius: node.radius };
}
export function CanvasNodeContent({ node, report }: { node: CanvasNode; report: PreviewSnapshot }) {
  if (node.kind === 'image') return <img src={node.src} alt={node.text || '报告图片'} draggable={false} />;
  if (node.kind === 'shape') return null;
  if (node.kind === 'text') return <div className="wc-text" style={{lineHeight:node.line_height??undefined}} data-canvas-text>{node.text}</div>;
  if (node.kind === 'metric'||node.kind==='table') {
    const label = report.metrics[node.binding]?.label || bindings[node.binding] || '自定义指标';
    const fields: Record<string, string> = { product_name: report.product.name, report_date: report.report_date,
      product_code: report.product.code, share_label: report.product.share_label, inception_date: report.product.inception_date,
      manager_name: report.brand_name || '待补充', strategy_text: report.strategy_text || '待补充',
      terms_text: report.terms.map(t => `${t.left_label}：${t.left_value}    ${t.right_label}：${t.right_value}`).join('\n') };
    function content(cell:GridCell){
      const key=cell.binding;
      if(!key)return cell.text
      const metric=report.metrics[key]
      if(report.data_status==='layout_demo')return '〔'+(metric?.label||bindings[key]||'自定义指标')+'〕'
      if(key in fields)return fields[key]
      if(metric?.raw!=null && metric.definition && (cell.places!=null||cell.grouped)){
        const txt=number(metric.raw,cell.places??metric.definition.decimals)
        if(txt!=='—')return (cell.grouped?txt:txt.replaceAll(',',''))+metric.definition.unit
      }
      return metric?.display||'待核定'
    }
    if(node.table){
      const t=node.table, hidden=coveredCells(t)
      const fraction=(arr:number[],n:number)=>100*n/arr.reduce((a,b)=>a+b,0)+'%'
      return <table data-canvas-text className="wc-table" style={{lineHeight:node.line_height??1.3}}>
        <colgroup>{t.widths.map((w,c)=><col key={c} style={{width:fraction(t.widths,w)}}/>)}</colgroup>
        <tbody>{t.cells.map((row,i)=><tr key={i} style={{height:fraction(t.heights,t.heights[i])}}>
          {row.map((cell,j)=>hidden.has(i+'-'+j)?null:<td key={j} colSpan={cell.colspan} rowSpan={cell.rowspan}
            style={{borderColor:node.border_color,background:t.header&&!i?t.header_fill:t.striped&&i%2===0?t.stripe_fill:undefined,color:t.header&&!i?'white':undefined,fontWeight:t.header&&!i?700:undefined}}>{content(cell)}</td>)}
        </tr>)}</tbody>
      </table>
    }
    const value=content({binding:node.binding});
    return <div className={`wc-metric${["report_date", "product_name"].includes(node.binding) ? " wc-metric-inline" : ""}`} style={{lineHeight:node.line_height??undefined}} data-canvas-text>{node.show_label !== false && <small>{label}</small>}<div style={{ whiteSpace: 'pre-wrap' }}>{value}</div></div>;
  }
  const data = report.chart_points.map(p => ({ date: p.date, value: p.value === null ? null : Number(p.value) }));
  const values = data.filter(p => p.value !== null);
  const width = node.width - node.border_width * 2 - 24, height = node.height - node.border_width * 2 - 100;
  const count = node.tick_count??Math.max(2, Math.floor(width / 190));
  const ticks = data.length ? [...new Set(Array.from({ length: count }, (_, i) => data[Math.round(i * (data.length - 1) / (count - 1))].date))] : [];
  return <div className="wc-chart"><div className="wc-chart-title">{node.text || '累计净值'}</div>{values.length ? <LineChart width={width} height={height} data={data} margin={{ top: 8, right: 48, bottom: 5, left: 0 }}>
    <CartesianGrid stroke="#e5e9ee" vertical={false} /><XAxis dataKey="date" ticks={ticks} interval={0} tick={{ fontSize: 13, fill: '#667184' }} tickLine={false} /><YAxis domain={['auto', 'auto']} width={65} tick={{ fontSize: 14, fill: '#667184' }} tickFormatter={v => Number(v).toFixed(2)} axisLine={false} tickLine={false} />
    <Line dataKey="value" type="linear" stroke={node.color} strokeWidth={node.line_width??3} dot={values.length === 1} isAnimationActive={false} />
  </LineChart> : <div className="wc-no-data" style={{ height }}>{report.data_status === 'layout_demo' ? '净值图占位 · 选择产品后显示实际曲线' : '暂无可用累计净值'}</div>}<small className="wc-chart-note">来源净值 · 非复权收益曲线 · 缺失值保留断点</small></div>;
}
export function CanvasDocument({ layout, report, children }: { layout: CanvasLayout; report: PreviewSnapshot; children?: React.ReactNode }) {
  return <article className="wc-page" data-report-root style={{ width: layout.width, height: layout.height, background: layout.background }}>
    {layout.nodes.filter(n=>!n.hidden).map(node => <div key={node.id} data-canvas-node={node.id} className="wc-node" style={nodeStyle(node)}><CanvasNodeContent node={node} report={report} /></div>)}
    {layout.show_source_footer !== false && <footer className="wc-source"><strong>内部核对草稿 · 收益指标及编辑文案未经核定</strong><div>{report.product.name} · {report.product.code} · {report.product.share_label} · 报告日期 {report.report_date} · 净值截至 {report.nav_date || '暂无'}</div><small>来源净值按保存版本冻结；不构成正式产品业绩材料。草稿 V{report.saved_revision || '待保存'}</small></footer>}
    {children}
  </article>;
}
