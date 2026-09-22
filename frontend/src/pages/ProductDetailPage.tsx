import { useState } from "react";
import { ArrowLeft, ArrowUpRight, Pencil } from "lucide-react";
import { number, lifecycleLabel, put, timestamp, type Product, type Audit } from "../api";
import { openingLabel, platformUrl, productTotal } from "../product-overview";
import { ActionForm, Field, val } from "../forms";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Empty, PageTitle } from "../components/workspace-primitives";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../components/ui/table";

type Props = {
  product: Product; isAdmin: boolean; canArchive: boolean; managerName: string;
  audits: Audit[]; onBack: () => void; onSaved: () => void;
  onNav: (product: Product, shareId?: string) => void;
  onMaterials: (product: Product) => void;
};

export function ProductDetailPage({ product, isAdmin, canArchive, managerName, audits, onBack, onSaved, onNav, onMaterials }: Props) {
  const [tab, setTab] = useState("basic");
  // Capture the version at edit time, so background polling cannot silently
  // replace the revision protecting an in-progress edit.
  const [editing, setEditing] = useState<Product | null>(null);
  const total = productTotal(product)?.latest;
  const url = platformUrl(product.custodian_url);
  const records = audits.filter(a => a.object_id === product.id && a.action === "product.operations_updated");
  return <div className="product-detail-page">
    <Button variant="ghost" onClick={onBack}><ArrowLeft size={15} />返回</Button>
    <PageTitle eyebrow={product.code} title={product.name} text={`${product.strategy || "策略待补充"} · ${lifecycleLabel(product.lifecycle_status)} · ${managerName}`}>
      {url && <a className="custodian-primary-link" href={url} target="_blank" rel="noopener noreferrer">{product.custodian_name}<ArrowUpRight size={16} /></a>}
      {isAdmin && <Button variant="outline" onClick={() => { setTab("custody"); setEditing(product); }}><Pencil size={14} />修改托管 / 开放安排</Button>}
    </PageTitle>
    <div className="product-detail-metrics">
      <div><span>总份额单位净值</span><strong>{total ? number(total.unit_nav) : "待确认"}</strong><small>{total?.valuation_date || "尚无有效总口径"}{total?.reversal ? " · 反账后" : ""}</small></div>
      <div><span>产品总份额（份）</span><strong>{number(total?.total_shares, 2)}</strong><small>使用托管总份额记录</small></div>
      <div><span>资产净值（{product.currency}）</span><strong>{number(total?.net_assets, 2)}</strong><small>与总份额同一估值日</small></div>
    </div>
    <div className="product-detail-tabs" aria-label="产品详情分区">{[["basic", "产品信息"], ["shares", "份额明细"], ["custody", "托管与开放安排"]].map(([id, label]) => <button key={id} aria-pressed={tab === id} onClick={() => { setTab(id); setEditing(null); }}>{label}</button>)}</div>
    {tab === "basic" && <section className="panel product-detail-info">
      <dl><div><dt>产品代码</dt><dd>{product.code}</dd></div><div><dt>管理人</dt><dd>{managerName}</dd></div><div><dt>投资策略</dt><dd>{product.strategy || "待补充"}</dd></div><div><dt>币种</dt><dd>{product.currency}</dd></div><div><dt>份额类别</dt><dd>{product.shares.map(s => s.name).join(" / ") || "待建立"}</dd></div><div><dt>托管平台</dt><dd>{url ? <a href={url} target="_blank" rel="noopener noreferrer">{product.custodian_name} ↗</a> : product.custodian_name || "待配置"}</dd></div><div><dt>下次开放</dt><dd>{product.next_open_date ? `${product.next_open_date} · ${openingLabel(product.opening_kind)}` : "待配置"}</dd></div><div><dt>材料截止</dt><dd>{product.materials_due_at?.replace("T", " ") || "待配置"}（北京时间）</dd></div></dl>
      <div className="row-actions"><Button variant="outline" onClick={() => onNav(product, productTotal(product)?.id)}>查看净值历史</Button>{canArchive && <Button variant="outline" onClick={() => onMaterials(product)}>查看产品资料</Button>}</div>
    </section>}
    {tab === "shares" && <section className="panel"><div className="panel-head"><h2>各类份额最新有效数据</h2></div>{product.shares.length ? <Table><TableHeader><TableRow>{["份额类别", "单位净值", "份额数量（份）", "估值日期", "操作"].map(x => <TableHead key={x}>{x}</TableHead>)}</TableRow></TableHeader><TableBody>{product.shares.map(s => <TableRow key={s.id}><TableCell>{s.name}</TableCell><TableCell>{number(s.latest?.unit_nav)}</TableCell><TableCell>{number(s.latest?.total_shares, 2)}</TableCell><TableCell>{s.latest?.valuation_date || "—"}</TableCell><TableCell><Button variant="ghost" onClick={() => onNav(product, s.id)}>历史与来源</Button></TableCell></TableRow>)}</TableBody></Table> : <Empty title="尚未建立份额" text="请先在台账维护中建立份额。" />}<p className="product-basis-note">总口径与 A/B 类分别记录；不同日期不混算，类别净值不取平均。</p></section>}
    {tab === "custody" && <>
      <section className="panel product-detail-info">
        {editing ? <ActionForm label="保存并记录" done={() => { setEditing(null); onSaved(); }} submit={form => put(`/products/${product.id}/operations`, {
          revision: editing.operations_revision, custodian_name: val(form, "custodian_name") || null,
          custodian_url: val(form, "custodian_url") || null, next_open_date: val(form, "next_open_date") || null,
          opening_kind: val(form, "opening_kind") || null, materials_due_at: val(form, "materials_due_at") || null,
          opening_note: val(form, "opening_note") || null, reason: val(form, "reason"),
        })}>
          <Field label="托管平台名称"><Input name="custodian_name" maxLength={100} defaultValue={editing.custodian_name || ""} /></Field>
          <Field label="托管平台地址" hint="填写已核实的 HTTPS 平台地址，点击后在新窗口打开。"><Input name="custodian_url" type="url" maxLength={1000} pattern="https://.*" defaultValue={editing.custodian_url || ""} placeholder="https://" /></Field>
          <div className="product-edit-grid"><Field label="下次开放日期"><Input name="next_open_date" type="date" defaultValue={editing.next_open_date || ""} /></Field><Field label="开放类型"><select name="opening_kind" defaultValue={editing.opening_kind || ""}><option value="">未配置</option><option value="both">申购 / 赎回开放</option><option value="subscription">申购开放</option><option value="redemption">赎回开放</option></select></Field></div>
          <Field label="材料截止时间（北京时间）"><Input name="materials_due_at" type="datetime-local" defaultValue={editing.materials_due_at?.slice(0, 16) || ""} /></Field>
          <Field label="开放安排说明"><textarea name="opening_note" maxLength={2000} defaultValue={editing.opening_note || ""} rows={2} placeholder="填写本次公告、材料要求及安排依据" /></Field>
          <Field label="修改原因"><textarea name="reason" required maxLength={2000} rows={2} /></Field>
          <Button type="button" variant="ghost" onClick={() => setEditing(null)}>取消修改</Button>
        </ActionForm> : <><dl><div><dt>托管平台</dt><dd>{product.custodian_name || "待配置"}</dd></div><div><dt>访问地址</dt><dd>{url ? <a href={url} target="_blank" rel="noopener noreferrer">{url} ↗</a> : "待配置"}</dd></div><div><dt>下次开放</dt><dd>{product.next_open_date || "待配置"} · {openingLabel(product.opening_kind)}</dd></div><div><dt>材料截止</dt><dd>{product.materials_due_at?.replace("T", " ") || "待配置"}（北京时间）</dd></div><div><dt>开放说明</dt><dd>{product.opening_note || "未填写"}</dd></div></dl>{isAdmin && <Button variant="outline" onClick={() => setEditing(product)}><Pencil size={14} />修改信息</Button>}</>}
      </section>
      {isAdmin && <section className="panel product-detail-info"><h2>最近修改记录</h2>{records.length ? records.map(a => <details key={a.id} className="product-operation-audit"><summary>{a.actor_name} · {timestamp(a.created_at)}</summary><pre>{JSON.stringify(a.details, null, 2)}</pre></details>) : <p className="muted">暂无记录；完整操作记录可在“业务留痕”查询。</p>}</section>}
    </>}
  </div>;
}
