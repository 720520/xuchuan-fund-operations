import { useState } from "react";
import { Pencil } from "lucide-react";
import { put, timestamp, useResource, type Audit, type Product, type ProductOperationRulePayload } from "../api";
import { platformUrl } from "../product-overview";
import { openingRuleLabel } from "../opening-rule";
import { ActionForm, Field, val } from "../forms";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { ErrorNote } from "./workspace-primitives";

const informationLabels: Record<string, string> = { established_on: "成立日期", filing_code: "备案编码", product_notes: "产品备注" };

export function ProductInformation({ product, managerName, isAdmin, revision, audits, onSaved, onRules, children }: {
  product: Product; managerName: string; isAdmin: boolean; revision: number; audits: Audit[];
  onSaved: () => void; onRules: () => void; children: React.ReactNode;
}) {
  const [editing, setEditing] = useState<Product | null>(null);
  const rules = useResource<ProductOperationRulePayload>(`/products/${product.id}/operation-rules`, revision);
  const active = rules.data?.versions.find(rule => rule.status === "active");
  const url = platformUrl(product.custodian_url);
  const records = audits.filter(audit => audit.object_id === product.id && audit.action === "product.information_updated");
  return <>
    {editing && <section className="panel product-detail-info">
      <h2>编辑产品信息与备注</h2>
      <ActionForm label="保存并记录" done={() => { setEditing(null); onSaved(); }} submit={form => put(`/products/${product.id}/information`, {
        revision: editing.operations_revision,
        established_on: val(form, "established_on") || null,
        filing_code: val(form, "filing_code") || null,
        product_notes: val(form, "product_notes") || null,
        reason: val(form, "reason"),
      })}>
        <Field label="成立日期"><Input name="established_on" type="date" defaultValue={editing.established_on || ""} /></Field>
        <Field label="备案编码"><Input name="filing_code" maxLength={80} defaultValue={editing.filing_code || ""} /></Field>
        <Field label="产品备注" hint="记录特殊约定、联系人和操作注意事项；相关原件可在“相关资料”页签中查看。"><textarea name="product_notes" rows={5} maxLength={5000} defaultValue={editing.product_notes || ""} /></Field>
        <Field label="修改原因"><Input name="reason" required maxLength={2000} /></Field>
        <Button type="button" variant="ghost" onClick={() => setEditing(null)}>取消</Button>
      </ActionForm>
    </section>}
    <div className="product-information-grid">
      <section className="panel product-detail-info">
        <div className="product-information-heading"><h2>基本信息</h2>{isAdmin && <Button variant="ghost" onClick={() => setEditing(product)}><Pencil size={14} />编辑信息</Button>}</div>
        <dl>
          <div><dt>产品代码</dt><dd>{product.code}</dd></div>
          <div><dt>管理人</dt><dd>{managerName}</dd></div>
          <div><dt>成立日期</dt><dd>{product.established_on || "待补充"}</dd></div>
          <div><dt>备案编码</dt><dd>{product.filing_code || "待补充"}</dd></div>
          <div><dt>托管平台</dt><dd>{url ? <a href={url} target="_blank" rel="noopener noreferrer">{product.custodian_name} ↗</a> : product.custodian_name || "待配置"}</dd></div>
          <div><dt>开放安排</dt><dd>{rules.loading && !rules.data ? "读取中…" : rules.error ? "暂不可用" : <>{active?.closed_ended ? "封闭式" : <>申购：{openingRuleLabel(active?.subscription_rule)}<br />赎回：{openingRuleLabel(active?.redemption_rule)}</>}</>}<Button variant="link" onClick={onRules}>查看开放与提醒</Button></dd></div>
        </dl>
        <details className="product-information-more"><summary>更多基本信息</summary><dl><div><dt>投资策略</dt><dd>{product.strategy || "待补充"}</dd></div><div><dt>份额类别 / 币种</dt><dd>{product.shares.map(share => share.name).join(" / ") || "待建立"} · {product.currency}</dd></div></dl></details>
        <ErrorNote error={rules.error} />
        {children}
      </section>
      <section className="panel product-detail-info product-notes">
        <div className="product-information-heading"><h2>产品备注</h2>{isAdmin && <Button variant="ghost" onClick={() => setEditing(product)}>{product.product_notes ? "修改" : "添加备注"}</Button>}</div>
        {product.product_notes ? <p className="product-notes-text">{product.product_notes}</p> : <p className="muted">暂无备注，可记录特殊约定、操作注意事项和联系人。</p>}
        {isAdmin && records.length > 0 && <details className="product-information-history"><summary>最近修改记录</summary>{records.map(record => {
          const details = record.details as { reason?: string; before?: Record<string, unknown>; after?: Record<string, unknown> };
          return <div key={record.id} className="product-operation-audit"><strong>{record.actor_name} · {timestamp(record.created_at)}</strong><p>{details?.reason}</p>{Object.entries(details?.after || {}).map(([key, value]) => <p key={key}>{informationLabels[key] || key}：{String(details?.before?.[key] || "未填写")} → {String(value || "未填写")}</p>)}</div>;
        })}</details>}
      </section>
    </div>
  </>;
}
