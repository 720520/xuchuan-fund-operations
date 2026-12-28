import { useState } from "react";
import { ArrowLeft, ArrowUpRight, Pencil } from "lucide-react";
import { number, lifecycleLabel, put, timestamp, type Product, type Audit, type Doc } from "../api";
import { platformUrl, productTotal, productTotalShares } from "../product-overview";
import { TotalSharesSource } from "../components/total-shares-source";
import { ActionForm, Field, val } from "../forms";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Empty, PageTitle } from "../components/workspace-primitives";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table";
import { PositionChangePanel } from "../components/position-change-panel";
import { ProductInvestorPositions } from "../components/product-investor-positions";
import { ProductOperationCard } from "../product-operation-card";
import { ValuationPanel } from "../components/valuation-panel";
import { ProductInformation } from "../components/product-information";
import FileLibrary from "../features/file-library/FileLibrary";
import { ProductDocuments } from "../components/product-documents";

function custodyAuditValue(audit: Audit, phase: "before" | "after", field: string): string {
  if (!audit.details || typeof audit.details !== "object") return "";
  const values = (audit.details as Record<string, unknown>)[phase];
  if (!values || typeof values !== "object") return "";
  const value = (values as Record<string, unknown>)[field];
  return typeof value === "string" ? value : "";
}

type Props = {
  product: Product; products: Product[]; isAdmin: boolean; canArchive: boolean; canWrite: boolean; managerId: string; managerName: string; revision: number;
  audits: Audit[]; onBack: () => void; onSaved: () => void;
  onNav: (product: Product, shareId?: string) => void;
  onReviewMaterial: (document: Doc) => void;
  canReadInvestors: boolean; canDownload: boolean; onOpenMail: (id: string) => void;
  canManageBusiness: boolean; onAddShare: () => void; onSchedule: () => void;
  onLifecycle: () => void; onUpload: () => void; onBusiness: () => void;
};

export function ProductDetailPage({ canReadInvestors, canDownload, onOpenMail, product, products, isAdmin, canArchive, canWrite, managerId, managerName, revision, audits, onBack, onSaved, onNav, onReviewMaterial, canManageBusiness, onAddShare, onSchedule, onLifecycle, onUpload, onBusiness }: Props) {
  const [showArchive, setShowArchive] = useState(false);
  const [tab, setTab] = useState("basic");
  // Capture the version at edit time, so background polling cannot silently
  // replace the revision protecting an in-progress edit.
  const [editing, setEditing] = useState<Product | null>(null);
  const closed = ["liquidated", "archived"].includes(product.lifecycle_status);
  const total = productTotal(product)?.latest;
  const url = platformUrl(product.custodian_url);
  const records = audits.filter(a => a.object_id === product.id && a.action === "product.operations_updated" && ["custodian_name", "custodian_url"].some(key => custodyAuditValue(a, "before", key) !== custodyAuditValue(a, "after", key)));
  return <div className="product-detail-page">
    <Button variant="ghost" onClick={onBack}><ArrowLeft size={15} />返回</Button>
    <PageTitle eyebrow={product.code} title={product.name} text={`${product.strategy || "策略待补充"} · ${lifecycleLabel(product.lifecycle_status)} · ${managerName}`}>
      {url && <a className="custodian-primary-link" href={url} target="_blank" rel="noopener noreferrer">{product.custodian_name}<ArrowUpRight size={16} /></a>}
      {canManageBusiness && <Button onClick={onBusiness}>新建申赎</Button>}
      {tab !== "basic" && tab !== "materials" && canWrite && canArchive && <Button variant="outline" onClick={onUpload}>上传资料</Button>}
    </PageTitle>
    {tab !== "valuation" && tab !== "basic" && tab !== "materials" && <div className="product-detail-metrics">
      <div><span>总份额单位净值</span><strong>{total ? number(total.unit_nav) : "待确认"}</strong><small>{total?.valuation_date || "尚无有效总口径"}{total?.reversal ? " · 反账后" : ""}</small></div>
      <div><span>产品总份额（份）</span><strong>{number(productTotalShares(product), 2)}</strong><TotalSharesSource basis={total?.total_shares_basis} canDownload={canDownload} /></div>
      <div><span>资产净值（{product.currency}）</span><strong>{number(total?.net_assets, 2)}</strong><small>与总份额同一估值日</small></div>
    </div>}
    {tab !== "valuation" && tab !== "basic" && tab !== "materials" && total?.source === "valuation_table" && <p className="product-basis-note">单位净值来自已采用估值表。资产净值和持仓分析请在“估值明细”查看。</p>}
    <div className="product-detail-tabs" aria-label="产品详情分区">{[["basic", "产品信息"], ["shares", "份额类别"], ["valuation", "估值明细"], ["materials", "相关资料"], ...(canReadInvestors ? [["investors", "投资者份额"]] : []), ["rules", "开放与提醒"], ["custody", "托管信息"]].map(([id, label]) => <button key={id} aria-pressed={tab === id} onClick={() => { setTab(id); setEditing(null); }}>{label}</button>)}</div>
    {tab === "valuation" && <ValuationPanel key={product.id} productId={product.id} revision={revision} canWrite={canWrite} onOpenMail={onOpenMail} onSaved={onSaved} />}
    {tab === "basic" && <>
      <ProductInformation product={product} managerName={managerName} isAdmin={isAdmin} revision={revision} audits={audits} onSaved={onSaved} onRules={() => setTab("rules")}>
      <div className="product-information-actions"><Button variant="ghost" onClick={() => onNav(product, productTotal(product)?.id)}>查看净值历史</Button>{isAdmin && <details><summary>更多产品设置</summary><div className="product-maintenance-actions"><Button variant="outline" onClick={onSchedule} disabled={closed}>应收设置</Button><Button variant="outline" onClick={onLifecycle}>变更状态</Button><Button variant="outline" onClick={() => { setTab("custody"); setEditing(product); }}>修改托管信息</Button></div></details>}</div>
      </ProductInformation>
    </>}
    {tab === "materials" && (canArchive ? <>
      <div className="product-document-collections mb-4" aria-label="资料来源">
        <button aria-pressed={!showArchive} onClick={() => setShowArchive(false)}>资料夹</button>
        <button aria-pressed={showArchive} onClick={() => setShowArchive(true)}>关联档案</button>
      </div>
      {showArchive ? <ProductDocuments key={product.id} productId={product.id} managerId={managerId} revision={revision} canWrite={canWrite} canDownload={canDownload} canReadInvestors={canReadInvestors} canManageInvestors={canManageBusiness} onUpload={onUpload} onReview={onReviewMaterial} />
        : <FileLibrary managerId={managerId} product={product} products={products} revision={revision} canWrite={canWrite} canDownload={canDownload} />}
    </> : <section className="panel product-detail-info"><h2>相关资料</h2><p className="muted">当前账号没有资料查看权限。</p></section>)}
    {tab === "shares" && <section className="panel"><div className="panel-head"><h2>各类份额最新有效数据</h2>{canWrite && <Button variant="outline" onClick={onAddShare} disabled={closed}>增加份额</Button>}</div>{product.shares.length ? <Table><TableHeader><TableRow>{["份额类别", "单位净值", "份额数量（份）", "估值日期", "操作"].map(x => <TableHead key={x}>{x}</TableHead>)}</TableRow></TableHeader><TableBody>{product.shares.map(s => <TableRow key={s.id}><TableCell>{s.name}</TableCell><TableCell>{number(s.latest?.unit_nav)}</TableCell><TableCell>{number(s.latest?.total_shares, 2)}</TableCell><TableCell>{s.latest?.valuation_date || "—"}</TableCell><TableCell><Button variant="ghost" onClick={() => onNav(product, s.id)}>历史与来源</Button></TableCell></TableRow>)}</TableBody></Table> : <Empty title="尚未建立份额" text="可在本页增加份额后查看数据。" />}<p className="product-basis-note">总口径与 A/B 类分别记录；不同日期不混算，类别净值不取平均。</p></section>}
    {tab === "investors" && canReadInvestors && <><ProductInvestorPositions total={total} key={product.id} productId={product.id} revision={revision} canDownload={canDownload} onOpenMail={onOpenMail} /><PositionChangePanel managerId={managerId} productId={product.id} revision={revision} canWrite={canManageBusiness && canWrite} canDownload={canDownload} onOpenMail={onOpenMail} onSaved={onSaved} /></>}
    {tab === "rules" && <ProductOperationCard product={product} managerId={managerId} canWrite={canWrite} isAdmin={isAdmin} revision={revision} onSaved={onSaved} />}
    {tab === "custody" && <>
      <section className="panel product-detail-info">
        {editing ? <ActionForm label="保存并记录" done={() => { setEditing(null); onSaved(); }} submit={form => put(`/products/${product.id}/operations`, {
          revision: editing.operations_revision, custodian_name: val(form, "custodian_name") || null,
          custodian_url: val(form, "custodian_url") || null, reason: val(form, "reason"),
        })}>
          <Field label="托管平台名称"><Input name="custodian_name" maxLength={100} defaultValue={editing.custodian_name || ""} /></Field>
          <Field label="托管平台地址" hint="填写已核实的 HTTPS 平台地址，点击后在新窗口打开。"><Input name="custodian_url" type="url" maxLength={1000} pattern="https://.*" defaultValue={editing.custodian_url || ""} placeholder="https://" /></Field>
          <Field label="修改原因"><textarea name="reason" required maxLength={2000} rows={2} /></Field>
          <Button type="button" variant="ghost" onClick={() => setEditing(null)}>取消修改</Button>
        </ActionForm> : <><dl><div><dt>托管平台</dt><dd>{product.custodian_name || "待配置"}</dd></div><div><dt>访问地址</dt><dd>{url ? <a href={url} target="_blank" rel="noopener noreferrer">{url} ↗</a> : "待配置"}</dd></div></dl>{isAdmin && <Button variant="outline" onClick={() => setEditing(product)}><Pencil size={14} />修改信息</Button>}</>}
      </section>
      {isAdmin && <section className="panel product-detail-info"><h2>最近修改记录</h2>{records.length ? records.map(a => <details key={a.id} className="product-operation-audit"><summary>{a.actor_name} · {timestamp(a.created_at)}</summary><dl>{[["custodian_name", "托管平台"], ["custodian_url", "访问地址"]].map(([key, label]) => <div key={key}><dt>{label}</dt><dd>{String(custodyAuditValue(a, "before", key) || "未配置")} → {String(custodyAuditValue(a, "after", key) || "未配置")}</dd></div>)}</dl></details>) : <p className="muted">暂无记录；完整操作记录可在“业务留痕”查询。</p>}</section>}
    </>}
  </div>;
}
