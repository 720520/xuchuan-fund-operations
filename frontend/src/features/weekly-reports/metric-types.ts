export type MetricDefinition = { key: string; name: string; unit: string; decimals: number; kind: 'source' | 'manual' | 'calculated'; description: string };
export type MetricDetails = {
  label?: string; review_status?: string; reason?: string | null; candidate_raw?: string | null; candidate_display?: string;
  levels?: [string, string];
  definition?: MetricDefinition; fingerprint?: string; cell_revision?: number; can_review?: boolean;
  source?: { kind: string; report_date?: string; nav_date?: string | null; value_date?: string; note?: string; record_id?: string | null; document_id?: string | null; record_revision?: number; source_type?: string; anomaly_count?: number };
  review?: { decision: string; note: string; by: string; at: string; current: boolean } | null;
};
export type MetricScope = { product_id?: string; share_id?: string; report_date?: string; key?: string };
export const metricStatus: Record<string, string> = { missing_data: '缺少数据', source_anomaly: '来源异常', not_calculated: '尚未计算', pending_review: '待人工核对', verified: '已核对', rejected: '已退回' };
