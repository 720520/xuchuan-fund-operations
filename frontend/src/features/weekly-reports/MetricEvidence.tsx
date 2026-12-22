import type { DisplayValue } from './types';
import { metricStatus } from './metric-types';
export function MetricEvidence({ value }: { value?: DisplayValue }) {
  if (!value) return <small>此报告尚未包含该指标，更新来源并保存新版本后可显示数值。</small>;
  if (!value.review_status) return <small>此保存版本尚无指标核对信息，可在核对后更新报告数据。</small>;
  return <div className="wr-metric-evidence"><strong>{metricStatus[value.review_status] || value.review_status}</strong><p>{value.reason}</p>
    {value.source?.nav_date && <p>来源日期：{value.source.nav_date}</p>}
    {value.source?.value_date && <p>适用日期：{value.source.value_date}</p>}
    {value.source?.note && <p>录入依据：{value.source.note}</p>}
    {value.source?.record_id && <p>来源记录：{value.source.record_id} · V{value.source.record_revision}</p>}
    {!!value.source?.anomaly_count && <p>历史来源中有 {value.source.anomaly_count} 条撤销或异常记录。</p>}
    {value.review && <p>{value.review.current ? '本次核对' : '原核对已失效'}：{value.review.by} · {new Date(value.review.at).toLocaleString('zh-CN')}<br />{value.review.note}</p>}
  </div>;
}
