import type { EditorialContent } from './types';
export type NodeKind = 'text' | 'shape' | 'image' | 'metric' | 'chart' | 'table';
export const bindings: Record<string, string> = { mtd:'本月以来',qtd:'本季以来',month:'近一月收益率',calmar:'卡玛比率',volatility:'年化波动率',unit_nav: '单位净值', accumulated_nav: '累计净值', annualized: '年化收益率', sharpe: '夏普比率', product_name: '产品名称', report_date: '报告日期', product_code: '产品代码', share_label: '报告份额', inception_date: '成立日期', manager_name: '管理机构', strategy_text: '策略介绍', terms_text: '产品要素', net_assets: '资产净值', total_shares: '总份额', week: '近一周收益率', three_months: '近三月收益率', six_months: '近半年收益率', ytd: '今年以来收益率', one_year: '近一年收益率', since: '成立以来收益率', drawdown_ytd: '今年以来最大回撤', drawdown_since: '成立以来最大回撤' };
export type CanvasNode = {
  id: string; kind: NodeKind; x: number; y: number; width: number; height: number;
  text: string; binding: keyof typeof bindings; src: string; font_size: number; bold: boolean;
  align: 'left' | 'center' | 'right'; color: string; fill: string; transparent: boolean;
  border_color: string; border_width: number; radius: number; locked: boolean;
  show_label?: boolean; hidden?: boolean;
  shape?: 'rect'|'slant'|'triangle'|'trapezoid'|'line'; line_height?: number|null;
  letter_spacing?: number; line_width?: number; tick_count?: number|null; table?:GridTable|null;
};
export type GridCell={text?:string;binding?:string|null;colspan?:number;rowspan?:number;places?:number|null;grouped?:boolean};
export type GridTable={cells:GridCell[][];widths:number[];heights:number[];header:boolean;striped:boolean;header_fill:string;stripe_fill:string};
export function newGrid():GridTable {
  return {cells:[[{text:'产品名称'},{text:'单位净值'},{text:'累计净值'},{text:'近一周'}],
      [{binding:'product_name'},{binding:'unit_nav'},{binding:'accumulated_nav'},{binding:'week'}]],
      widths:[250,100,100,100],heights:[50,60],header:true,striped:true,header_fill:'#406fc1',stripe_fill:'#eff4fb'}
}
export function coveredCells(grid:GridTable) {
  const covered=new Set<string>()
  grid.cells.forEach((row,i)=>row.forEach((cell,j)=>{
    for(let r=i;r<i+(cell.rowspan||1);r++)for(let c=j;c<j+(cell.colspan||1);c++){
      if(r!==i||c!==j)covered.add(r+'-'+c)
    }
  }))
  return covered;
}
export function pageCopy(layout:CanvasLayout,page:number):CanvasLayout|null {
  if(layout.height%1810!==0 || layout.height>=9050)return null;
  const copies=layout.nodes.filter(n=>n.y>=page*1810&&n.y<(page+1)*1810)
    .map(n=>({...n,id:createReportId(),y:layout.height+n.y-page*1810}))
  const next={...layout,height:layout.height+1810,paginate:true,nodes:[...layout.nodes,...copies]};
  if(next.nodes.length>60||copies.some(n=>n.y+n.height>canvasContentHeight(next)))return null;
  return next
}
export type CanvasLayout = { version: 1; width: 1280; height: number; paginate?: boolean; background: string; show_source_footer?: boolean; nodes: CanvasNode[] };
export function canvasContentHeight(layout: CanvasLayout): number {
  return layout.height - (layout.show_source_footer !== false ? 110 : 0);
}
export function createReportId(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  // Intranet HTTP pages can use getRandomValues even when randomUUID is unavailable.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-');
}

export function makeNode(kind: NodeKind, patch: Partial<CanvasNode> = {}): CanvasNode {
  return { id: patch.id ?? createReportId(), kind, x: 80, y: 320, width: kind === 'chart' ? 1000 : 360, height: kind === 'chart' ? 460 : 110,
    text: kind === 'text' ? '双击编辑文字' : kind === 'chart' ? '累计净值' : '', binding: 'unit_nav', src: '', font_size: 24,
    show_label: true, bold: false, align: 'left', color: '#263344', fill: kind === 'shape' ? '#3f70ba' : '#ffffff', transparent: kind !== 'shape',
    border_color: '#dce3ec', border_width: 0, radius: 0, locked: false, ...(kind==='table'?{width:1120,height:155,font_size:21,table:newGrid(),align:'center' as const}:{}), ...patch };
}
export function fitNode(node: CanvasNode, patch: Partial<CanvasNode>, contentHeight = 1700): CanvasNode {
  const n = { ...node, ...patch };
  const minW = n.kind === 'chart' ? 320 : 40, minH = n.kind === 'chart' ? 200 : 30;
  n.width = Math.max(minW, Math.min(1280, n.width)); n.height = Math.max(minH, Math.min(contentHeight, n.height));
  n.x = Math.round(Math.max(0, Math.min(1280 - n.width, n.x)) * 10) / 10;
  n.y = Math.round(Math.max(0, Math.min(contentHeight - n.height, n.y)) * 10) / 10;
  return n;
}
export function initialCanvas(content: EditorialContent): CanvasLayout {
  return { version: 1, width: 1280, height: 1810, background: '#ffffff', nodes: [
    makeNode('shape', { id: 'header', x: 0, y: 0, width: 1280, height: 220, locked: true }),
    makeNode('shape', { id: 'rule', x: 0, y: 220, width: 1280, height: 30, fill: '#ed8837', locked: true }),
    makeNode('text', { id: 'title', x: 48, y: 45, width: 1184, height: 100, font_size: 42, bold: true, color: '#ffffff', text: content.title }),
    makeNode('metric', { id: 'date', x: 48, y: 150, width: 1184, height: 60, font_size: 22, color: '#ffffff', binding: 'report_date' }),
    ...(['unit_nav', 'accumulated_nav', 'annualized', 'sharpe'] as const).map((binding, i) => makeNode('metric', { id: binding, binding, x: 48 + i * 300, y: 285, width: 284, height: 145, font_size: 32, bold: true, fill: '#f2f6fc', transparent: false, border_width: 1, radius: 8 })),
    makeNode('chart', { id: 'chart', x: 48, y: 470, width: 1184, height: 500 }),
    makeNode('text', { id: 'strategy-heading', x: 48, y: 1000, width: 1184, height: 70, text: '策略介绍', font_size: 30, bold: true, color: '#3f70ba' }),
    makeNode('text', { id: 'strategy', x: 48, y: 1080, width: 1184, height: 260, text: content.strategy_text || '双击填写策略介绍', font_size: 24 }),
    makeNode('text', { id: 'features', x: 48, y: 1360, width: 1184, height: 100, text: content.feature_text || '产品特点：双击填写', font_size: 22, fill: '#fff4e9', transparent: false }),
    makeNode('text', { id: 'terms', x: 48, y: 1490, width: 1184, height: 180, font_size: 20, text: content.terms.map(t => `${t.left_label}：${t.left_value}    ${t.right_label}：${t.right_value}`).join('\n') }),
  ] };
}
