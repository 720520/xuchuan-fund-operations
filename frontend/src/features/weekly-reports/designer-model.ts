import { initialCanvas, makeNode, type CanvasLayout } from './canvas-model';
import { reportSections, type EditorialContent, type PreviewSnapshot } from './types';
export const blankCanvas = (): CanvasLayout => ({ version: 1, width: 1280, height: 1810, background: '#ffffff', show_source_footer: false, nodes: [] });
export function systemCanvas(kind: 'standard' | 'compact'): CanvasLayout {
  const content: EditorialContent = { title: '产品周报', template: 'standard', strategy_text: '', feature_text: '', terms: [], section_order: reportSections.map(s => s.key), hidden_sections: [] };
  const layout = initialCanvas(content);
  layout.nodes = layout.nodes.filter(n => !['features'].includes(n.id)).map(n => {
    if (n.id === 'title') return { ...n, kind: 'metric', binding: 'product_name', show_label: false };
    if (n.id === 'strategy') return { ...n, kind: 'metric', binding: 'strategy_text', show_label: false, text: '' };
    if (n.id === 'terms') return { ...n, kind: 'metric', binding: 'terms_text', show_label: false, text: '', y: 1380, height: 280 };
    return n;
  });
  if (kind === 'compact') {
    layout.nodes = layout.nodes.filter(n => !['strategy-heading', 'strategy', 'terms'].includes(n.id)).map(n => n.id === 'chart' ? { ...n, height: 900 } : n);
    layout.nodes.push(makeNode('metric', { id: 'share', x: 48, y: 1460, width: 600, height: 90, binding: 'share_label' }));
  }
  return layout;
}
export function placeholderSnapshot(): PreviewSnapshot {
  return { schema_version: 'weekly-preview/1', data_status: 'layout_demo', template: 'standard',
    product: { name: '〔产品名称〕', short_name: '〔产品名称〕', code: '〔产品代码〕', share_label: '〔报告份额〕', inception_date: '〔成立日期〕', strategy: '〔策略介绍〕' },
    report_date: '〔报告日期〕', nav_date: null, notice: '版式设计占位，不是产品数据', metrics: {}, benchmark: {}, chart_title: '净值图占位', chart_points: [], monthly: [], strategy_text: '〔策略介绍〕', terms: [], provenance: {}, brand_name: '〔管理机构〕' };
}
export type SavedTemplate = { id: string; name: string; revision: number; latest_revision: number; canvas: CanvasLayout; updated_at: string };
