import { ArrowUpRight, Landmark } from "lucide-react";
import { lifecycleLabel, number, type Product } from "../api";
import { platformUrl, productTotal, productTotalShares } from "../product-overview";
import { Status } from "./workspace-primitives";
import { TotalSharesSource } from "./total-shares-source";

export function ProductCards({ products, onSelect, canDownload }: { products: Product[]; onSelect: (product: Product) => void; canDownload: boolean }) {
  return <div className="product-card-scroll" role="region" aria-label="产品卡片列表，可上下滚动" tabIndex={0}><div className="product-card-grid">{products.map(product => {
    const total = productTotal(product)?.latest;
    const url = platformUrl(product.custodian_url);
    return <article className="product-summary-card" key={product.id}>
      <button className="product-card-main" onClick={() => onSelect(product)} aria-label={`查看${product.name}产品详情`}>
        <span className="product-card-top"><span>{product.code}</span><Status state={product.lifecycle_status} text={lifecycleLabel(product.lifecycle_status)} /></span>
        <strong className="product-card-name">{product.name}</strong>
        <span className="product-card-strategy">{product.strategy || "策略待补充"} · {product.currency}</span>
        <span className="product-card-value-label">总份额单位净值{total?.reversal ? " · 反账后" : ""}</span>
        <strong className="product-card-value">{total ? number(total.unit_nav) : "待确认"}</strong>
        <span className="product-card-secondary"><span><b>{number(productTotalShares(product), 2)}</b><small>产品总份额（份）</small></span><span><b>{total?.valuation_date || "—"}</b><small>估值日期</small></span></span>
      </button>
      <TotalSharesSource basis={total?.total_shares_basis} canDownload={canDownload} />
      <div className="product-card-custody"><Landmark size={15} /><span>托管</span>{url ? <a href={url} target="_blank" rel="noopener noreferrer" aria-label={`前往${product.custodian_name}托管平台`}>{product.custodian_name}<ArrowUpRight size={14} /></a> : <button onClick={() => onSelect(product)}>{product.custodian_name || "待配置"}<ArrowUpRight size={14} /></button>}</div>
    </article>;
  })}</div></div>;
}
