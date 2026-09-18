import { Plus, Search } from "lucide-react";

import {
  lifecycleLabel,
  sourceLabel,
  timestamp,
  type Candidate,
  type Doc,
  type Product,
  type ProductFiling,
} from "../api";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Empty, PageTitle, Status } from "../components/workspace-primitives";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "../components/ui/table";

export type PendingProduct = {
  document: Doc;
  candidate: Candidate;
  sourceCount: number;
  nameVariants: string[];
};

type Props = {
  canWrite: boolean;
  canArchive: boolean;
  isAdmin: boolean;
  loading: boolean;
  pendingProducts: PendingProduct[];
  filings: ProductFiling[];
  products: Product[];
  search: string;
  showHidden: boolean;
  onSearch: (value: string) => void;
  onShowHidden: (value: boolean) => void;
  onCreateFiling: () => void;
  onCreateProduct: () => void;
  onConfirmCandidate: (candidate: Candidate, documentId: string) => void;
  onCompleteFiling: (id: string) => void;
  onViewNav: (product: Product) => void;
  onViewMaterials: (product: Product) => void;
  onUpload: (product: Product) => void;
  onAddShare: (product: Product) => void;
  onSchedule: (product: Product) => void;
  onLifecycle: (product: Product) => void;
};

export function ProductsPage(props: Props) {
  const activeFilings = props.filings.filter((filing) => filing.status === "in_progress");
  const visibleProducts = props.products.filter((product) =>
    (product.name + product.code).includes(props.search),
  );
  return (
    <>
      <PageTitle eyebrow="YOUR FUND UNIVERSE" title="产品台账" text="每只产品、每类份额，都有清晰的归属。">
        {props.canWrite && <div className="row-actions"><Button variant="outline" onClick={props.onCreateFiling}>新建产品备案</Button><Button onClick={props.onCreateProduct}><Plus />人工创建产品</Button></div>}
      </PageTitle>

      {props.pendingProducts.length > 0 && (
        <section className="panel">
          <div className="panel-head"><div><h2>待确认产品</h2><p>来自邮件或上传附件，尚未写入正式产品台账。</p></div><span className="muted">{props.pendingProducts.length} 项</span></div>
          <Table>
            <TableHeader><TableRow>{["候选产品", "份额类别", "材料来源", "操作"].map((label) => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
            <TableBody>
              {props.pendingProducts.map(({ document, candidate, sourceCount, nameVariants }) => (
                <TableRow key={`${document.id}:${candidate.product_code || candidate.product_name}`}>
                  <TableCell><strong>{candidate.product_name || "名称待核对"}</strong><small className="block-sub">{candidate.product_code || "代码待核对"}</small>{nameVariants.length > 1 && <small className="parse-error">名称存在 {nameVariants.length} 种写法，请核对</small>}</TableCell>
                  <TableCell>{candidate.share_class || "待核对"}</TableCell>
                  <TableCell>{sourceLabel(document.source)}<small className="block-sub">{document.filename}</small>{sourceCount > 1 && <small className="block-sub">共 {sourceCount} 份历史材料</small>}</TableCell>
                  <TableCell>{props.canWrite && <Button variant="outline" onClick={() => props.onConfirmCandidate(candidate, document.id)}>核对并加入产品</Button>}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </section>
      )}

      {activeFilings.length > 0 && (
        <section className="panel">
          <div className="panel-head"><div><h2>进行中的产品备案</h2><p>第一阶段记录拟设产品；完整备案节点后续补充。</p></div><span className="muted">{activeFilings.length} 项</span></div>
          <Table>
            <TableHeader><TableRow>{["拟设产品", "份额类别", "状态", "创建时间", "操作"].map((label) => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
            <TableBody>
              {activeFilings.map((filing) => <TableRow key={filing.id}><TableCell><strong>{filing.name}</strong><small className="block-sub">{filing.code}</small></TableCell><TableCell>{filing.shares.join(" / ")}</TableCell><TableCell><Status state={filing.status} /></TableCell><TableCell>{timestamp(filing.created_at)}</TableCell><TableCell>{props.canWrite && <Button variant="outline" onClick={() => props.onCompleteFiling(filing.id)}>备案结束，加入产品</Button>}</TableCell></TableRow>)}
            </TableBody>
          </Table>
        </section>
      )}

      <section className="panel">
        <div className="list-tools">
          <div className="search-inline"><Search size={16} /><Input aria-label="搜索产品" placeholder="搜索产品名称或代码" value={props.search} onChange={(event) => props.onSearch(event.target.value)} /></div>
          <label className="check-line compact-check"><input type="checkbox" checked={props.showHidden} onChange={(event) => props.onShowHidden(event.target.checked)} />显示已清算及已归档</label>
          <span className="muted">{props.products.length} 只产品{props.showHidden && ` · 已清算/归档 ${props.products.filter((product) => ["liquidated", "archived"].includes(product.lifecycle_status)).length}`}</span>
        </div>
        {props.products.length ? (
          <Table>
            <TableHeader><TableRow>{["产品名称", "生命周期", "份额类别", "发送频率", "接收截止", "策略 / 币种", "操作"].map((label) => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
            <TableBody>
              {visibleProducts.map((product) => {
                const closed = ["liquidated", "archived"].includes(product.lifecycle_status);
                return <TableRow key={product.id} className={closed ? "muted-row" : undefined}>
                  <TableCell><strong>{product.name}</strong><small className="block-sub">{product.code}</small></TableCell>
                  <TableCell><Status state={product.lifecycle_status} text={lifecycleLabel(product.lifecycle_status)} />{product.lifecycle_date && <small className="block-sub">{product.lifecycle_date}</small>}</TableCell>
                  <TableCell>{product.shares.map((share) => share.name).join(" / ")}</TableCell>
                  <TableCell>{!product.expected || product.frequency === "off" ? "不纳入应收" : product.frequency === "weekly" ? "周频" : "日频"}</TableCell>
                  <TableCell>{product.frequency === "daily" ? "15:00" : product.cutoff}</TableCell>
                  <TableCell>{product.strategy || "未填写"}<small className="block-sub">{product.currency}</small></TableCell>
                  <TableCell><div className="row-actions">
                    <Button variant="ghost" onClick={() => props.onViewNav(product)}>查看</Button>
                    {props.canArchive && <Button variant="ghost" onClick={() => props.onViewMaterials(product)}>资料</Button>}
                    {props.canWrite && <Button variant="ghost" onClick={() => props.onUpload(product)}>上传资料</Button>}
                    {props.canWrite && <Button variant="ghost" onClick={() => props.onAddShare(product)} disabled={closed}>增加份额</Button>}
                    {props.isAdmin && <Button variant="ghost" onClick={() => props.onSchedule(product)} disabled={closed}>应收设置</Button>}
                    {props.isAdmin && <Button variant="ghost" onClick={() => props.onLifecycle(product)}>变更状态</Button>}
                  </div></TableCell>
                </TableRow>;
              })}
            </TableBody>
          </Table>
        ) : <Empty title={props.loading ? "正在读取产品…" : "暂无产品"} text="可人工创建、从邮件候选确认，或在产品备案结束后转入。" />}
        <div className="table-footer"><span>产品代码在同一管理人内唯一</span><span>份额独立核对 · 管理人隔离</span></div>
      </section>
    </>
  );
}
