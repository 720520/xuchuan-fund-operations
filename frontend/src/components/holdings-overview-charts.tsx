import { useState, type CSSProperties } from "react";
import { valuationAmount as amount } from "../valuation";
import { directionalAmounts, fundingRows, holdingKind, numeric, type portfolioStats, shortProduct, total,
  type HoldingKind, type OverviewProduct } from "../holdings-overview";

export type ChartDetail = { kind: HoldingKind; productId?: string; category?: string; account?: string };
const colors = ["#28645e", "#55948b", "#96b9b0", "#b5c7ce", "#c7aa76", "#e0c9a3"];

export function ProductScaleChart({ products, open }: { products: OverviewProduct[]; open: (p: OverviewProduct) => void }) {
  const [hovered, setHovered] = useState<string | null>(null);
  if (!products.length) return <p className="license-empty">缺少有效明细，未覆盖产品不按零规模处理。</p>;
  const items = products.map(p => ({ p, value: numeric(p.snapshot?.summary.net_assets) }))
    .sort((a, b) => (b.value ?? -Infinity) - (a.value ?? -Infinity));
  const sum = total(items.map(i => i.p.snapshot?.summary.net_assets));
  const canShare = sum !== null && sum > 0 && items.every(i => i.value !== null && i.value >= 0);
  const active = items.find(i => i.p.id === hovered);
  let offset = 0;
  return <>
    <div className="license-scale-body">
      <div className="license-donut" role="img" aria-label={canShare ? `已覆盖${items.length}只产品净资产占比，具体金额见旁侧产品列表` : "当前净资产不适合计算占比，请查看产品金额"}>
        <svg viewBox="0 0 200 200" aria-hidden="true">
          <circle cx="100" cy="100" r="78" fill="none" stroke="#edf0ed" strokeWidth="23" />
          {canShare && items.map((item, i) => {
            const share = item.value! / sum! * 100, start = offset; offset += share;
            return <circle key={item.p.id} cx="100" cy="100" r="78" pathLength="100" fill="none"
              stroke={colors[i % colors.length]} strokeWidth={hovered === item.p.id ? 28 : 23}
              strokeDasharray={`${Math.max(0, share - Math.min(0.8, share / 6))} ${100 - Math.max(0, share - Math.min(0.8, share / 6))}`}
              strokeDashoffset={-start} transform="rotate(-90 100 100)" opacity={hovered && hovered !== item.p.id ? .35 : 1} />;
          })}
        </svg>
        <div className="license-donut-label"><span>{active ? shortProduct(active.p) : "已覆盖净资产"}</span><strong>{amount(active ? active.value : sum)}</strong><small>万元{active && canShare ? ` / ${(active.value! / sum! * 100).toFixed(1)}%` : ""}</small></div>
      </div>
      <div className="license-scale-chart" aria-label="产品规模排名">
        <div className="license-scale-head"><span>产品</span><span>净资产 / 万元</span></div>
        {items.map((item, i) => <button type="button" key={item.p.id} onClick={() => open(item.p)}
          onMouseEnter={() => setHovered(item.p.id)} onMouseLeave={() => setHovered(null)} onFocus={() => setHovered(item.p.id)} onBlur={() => setHovered(null)}
          aria-label={`${shortProduct(item.p)} ${amount(item.value)}万元，查看明细`}>
          <i style={{ background: colors[i % colors.length] }} /><span title={shortProduct(item.p)}>{shortProduct(item.p)}</span>
          <strong>{amount(item.value)}<small>{canShare ? `${(item.value! / sum! * 100).toFixed(1)}%` : "占比不可用"}</small></strong>
        </button>)}
      </div>
    </div>
    <p className="license-note">仅含同日有效明细，点击产品展开持仓。</p>
  </>;
}

type Column = { id: string; label: string; values: (number | null)[]; detail: ChartDetail; unknown?: boolean };
export function HoldingsChart({ stats: s, kind, open }: { stats: ReturnType<typeof portfolioStats>; kind: HoldingKind; open: (d: ChartDetail) => void }) {
  const derivative = kind === "future" || kind === "option";
  if (!s.covered.length) return <p className="license-empty">缺少有效明细，无法判断持仓，未按零处理。</p>;
  const labels = kind === "future" ? ["多头", "空头"] : kind === "option" ? ["买方资产", "卖方负债"] : ["账面金额"];
  let values: Column[];
  if (derivative) {
    const byProduct = new Map<string, typeof s.rows>();
    for (const row of kind === "future" ? s.futures : s.options) {
      const group = byProduct.get(row.product.id);
      if (group) group.push(row);
      else byProduct.set(row.product.id, [row]);
    }
    values = s.covered.map(p => {
      const hs = byProduct.get(p.id) || [];
      const sides = directionalAmounts(hs);
      return { id: p.id, label: shortProduct(p), count: hs.length, detail: { kind, productId: p.id },
        values: [sides.buy, sides.sell], unknown: Boolean(sides.unknown) };
    }).filter(v => v.count).sort((a, b) => Math.max(...b.values.map(v => v ?? 0)) - Math.max(...a.values.map(v => v ?? 0)));
  } else {
    const funds = kind === "funds", rows = funds ? fundingRows(s.covered) : s.rows.filter(h => holdingKind(h) === kind);
    values = [...new Set(rows.map(h => funds ? h.code : h.category))].map(key => ({ id: key,
      label: funds ? rows.find(h => h.code === key)!.name : key,
      detail: funds ? { kind, account: key } : { kind, category: key },
      values: [total(rows.filter(h => (funds ? h.code : h.category) === key).map(h => h.market_value))],
    }));
  }
  const shown = values.slice(0, 6), max = Math.max(...shown.flatMap(v => v.values.map(n => Math.abs(n ?? 0))), 1);
  const ceiling = Math.ceil(max / 10 ** (Math.floor(Math.log10(max)) - 1)) * 10 ** (Math.floor(Math.log10(max)) - 1);
  const totals = kind === "future" ? [s.long, s.short] : kind === "option" ? [s.buy, s.sell]
    : kind === "security" ? [s.security] : labels.map((_, i) => total(values.map(v => v.values[i])));
  const negative = values.some(v => v.values.some(n => n !== null && n < 0));
  return <>
    <div className="license-chart-summary">{labels.map((label, i) => <div key={label}><span><i className={i ? "secondary" : ""} />{label}</span><strong>{amount(totals[i])}<small>万元</small></strong></div>)}<span className="license-chart-unit">{kind === "future" ? "合约名义金额" : "账面价值"}{negative ? "（柱高取绝对值）" : ""}</span></div>
    {values.some(v => v.unknown) && <p className="license-warning">买卖方向待确认的记录未计入分项，点击明细可核对。</p>}
    {shown.length ? <div className="license-column-chart">
      <div className="license-y-axis" aria-hidden="true">{[1, .5, 0].map(n => <span key={n}>{amount(ceiling * n)}</span>)}</div>
      <div className="license-columns" style={{ "--column-count": shown.length } as CSSProperties}>
        <div className="license-chart-grid" aria-hidden="true"><i /><i /><i /></div>
        {shown.map(v => <button type="button" key={v.id} className="license-column-button" onClick={() => open(v.detail)}
          aria-label={`${v.label}，${v.values.map((n, i) => `${labels[i]}${amount(n)}万元`).join("，")}${v.unknown ? "，有方向待确认" : ""}，查看明细`}>
          <span className="license-column-bars">{v.values.map((n, i) => <i key={i} className={i ? "secondary" : ""} style={{ height: `${Math.abs(n ?? 0) / ceiling * 100}%` }} />)}</span>
          <span className="license-column-name">{v.label}</span>
          <span className="license-column-values">{v.values.map((n, i) => <span key={i}><i className={i ? "secondary" : ""} />{amount(n)}</span>)}{v.unknown && <small>方向待确认</small>}</span>
        </button>)}
      </div>
    </div> : <p className="license-empty">已覆盖产品暂无该类记录。</p>}
    <p className="license-note">{values.length > 6 ? "图中展示前6项，全部记录见明细。" : ""}{kind === "future" ? "多空分别展示，不跨产品抵消。" : kind === "option" ? "买卖方不等于看涨看跌，账面价值不代表风险敞口。" : kind === "funds" ? "科目余额不直接等于账户可用资金或交易占用保证金。" : "基金未穿透底层资产，点击类别查看明细。"}</p>
  </>;
}
