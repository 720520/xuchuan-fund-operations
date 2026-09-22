import { ArrowRight } from "lucide-react";
import type { Product } from "../api";
import { ProductCards } from "../components/product-cards";
import { Button } from "../components/ui/button";
import { Empty, PageTitle } from "../components/workspace-primitives";

export function ProductOverviewPage({ products, loading, onSelect, onMaintain }: {
  products: Product[]; loading: boolean; onSelect: (product: Product) => void; onMaintain: () => void;
}) {
  return <>
    <PageTitle eyebrow="PRODUCT OVERVIEW" title="产品总览" text={`${products.length} 只在管产品 · 一产品一卡，向下滚动查看全部产品。`}>
      <Button variant="outline" onClick={onMaintain}>台账维护<ArrowRight size={15} /></Button>
    </PageTitle>
    {products.length ? <ProductCards products={products} onSelect={onSelect} /> : <Empty title={loading ? "正在读取产品…" : "暂无在管产品"} text="创建或确认产品后显示；没有总口径时不会以 A/B 类净值替代。" />}
  </>;
}
