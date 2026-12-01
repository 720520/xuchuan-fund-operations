import { useState } from "react";
import { post, type Product, type ProductCandidateGroup, type ProductCandidateResult } from "../api";
import { useQueryResource } from "../query-resource";
import { ProductForm, ActionForm, Field, val } from "../forms";
import { Button } from "./ui/button";
import { ErrorNote } from "./workspace-primitives";

type CandidateResponse = { manager_id: string; manager_name: string; items: ProductCandidateGroup[] };
export function MailProductCandidates({ mailId, revision, canWrite, onChanged, onOpenProduct }: {
  mailId: string; revision: number; canWrite: boolean; onChanged?: () => void; onOpenProduct?: (id: string) => void;
}) {
  const [refresh, setRefresh] = useState(0);
  const state = useQueryResource<CandidateResponse>(`/mail-items/${mailId}/product-candidates`, revision + refresh);
  return <><ErrorNote error={state.error} />{state.data && <ProductCandidateList
    managerId={state.data.manager_id} managerName={state.data.manager_name} groups={state.data.items}
    revision={revision + refresh} canWrite={canWrite} onChanged={() => { setRefresh(n => n + 1); onChanged?.(); }} onOpenProduct={onOpenProduct} />}</>;
}

export function ProductCandidateList({ managerId, managerName, groups, revision, canWrite, onChanged, onOpenProduct }: {
  managerId: string; managerName?: string; groups: ProductCandidateGroup[]; revision: number;
  canWrite: boolean; onChanged?: () => void; onOpenProduct?: (id: string) => void;
}) {
  const [editing, setEditing] = useState<{ key: string; mode: "create" | "link" } | null>(null);
  const [deferred, setDeferred] = useState<string[]>([]);
  const [success, setSuccess] = useState<ProductCandidateResult | null>(null);
  const products = useQueryResource<Product[]>(editing?.mode === "link"
    ? `/managers/${managerId}/products?include_hidden=true` : null, revision);
  const saved = () => { setEditing(null); onChanged?.(); };
  if (!groups.length && !success) return null;
  return <section className="mail-product-candidates" aria-label="邮件中的待建档产品">
    {success && <div className="inline-note" role="status">产品已建立或关联，已安排重新处理 {success.requeued_documents} 份相关资料。解析结果会按原有规则校验。
      {onOpenProduct && <Button variant="ghost" onClick={() => onOpenProduct(success.id)}>查看产品</Button>}
    </div>}
    {groups.filter(group => !deferred.includes(group.key)).map(group => {
      const current = editing?.key === group.key ? editing.mode : null;
      const existingProducts = group.matching_products.filter(p => p.code === group.candidate.product_code || p.id === group.share_code_product_id);
      const existing = existingProducts.length > 0;
      return <article className="mail-product-candidate" key={group.key}>
        <div className="mail-detail-heading"><h3>{existing ? "产品资料待核对" : "发现未建档产品"}</h3><span>{group.source_count} 份相关附件</span></div>
        <strong>{group.candidate.product_name || "产品名称待核对"}</strong>
        <p className="muted">产品代码：{group.candidate.product_code || "待补充"}{managerName ? ` · 所属管理人：${managerName}` : ""}</p>
        <p className="muted">份额类别：{group.candidate.share_class || "待核对"} · 依据：{group.document.filename}</p>
        {(group.code_variants?.length || 0) > 1 && <p className="inline-note">同一产品的份额代码已归并：{group.code_variants!.map(item => `${item.code || "未提供代码"}（${item.shares.join("、") || "类别待核对"}）`).join("；")}。建立一个产品，按份额类别分别解析。</p>}
        {group.name_variants.length > 1 && <p className="inline-note">同一代码出现不同名称：{group.name_variants.join("；")}。请核对当前附件，本次仅处理与所确认名称一致的资料。</p>}
        {existing && <p className="inline-note">对应产品已建档：{existingProducts.map(p => `${p.code} · ${p.name}`).join("；")}。请选择关联已有产品；名称不一致时请先核对产品台账。</p>}
        {canWrite ? <div className="row-actions">
          {!existing && <Button disabled={Boolean(editing && !current)} onClick={() => setEditing({ key: group.key, mode: "create" })}>核对并建立产品</Button>}
          <Button variant="outline" disabled={Boolean(editing && !current)} onClick={() => setEditing({ key: group.key, mode: "link" })}>关联已有产品</Button>
          <Button variant="ghost" onClick={() => { if (current) setEditing(null); setDeferred(ids => [...ids, group.key]); }}>暂不处理</Button>
        </div> : <p className="inline-note">请由有产品维护权限的人员核对并建档。</p>}
        {current && <div className="mail-product-editor">
          <div className="mail-detail-heading"><h3>{current === "create" ? "核对产品信息" : "选择已有产品"}</h3><Button variant="ghost" onClick={() => setEditing(null)}>收起</Button></div>
          {current === "create" ? <ProductForm key={group.document.id} managerId={managerId} candidate={group.candidate} documentId={group.document.id} onCreated={setSuccess} done={saved} />
            : <><ErrorNote error={products.error} /><ActionForm label="确认关联并重新处理资料" done={saved} submit={async form => {
              const result = await post<ProductCandidateResult>(`/documents/${group.document.id}/link-product`, { product_id: val(form, "product_id") });
              setSuccess(result);
            }}><Field label="已有产品"><select name="product_id" required defaultValue={group.matching_products.length === 1 ? group.matching_products[0].id : ""}>
              <option value="">{products.loading ? "正在读取产品…" : "请选择产品"}</option>
              {(products.data || []).map(p => <option key={p.id} value={p.id}>{p.code} · {p.name}</option>)}
            </select></Field><p className="inline-note">关联时核对附件中的代码和名称；不会修改已有产品信息。</p></ActionForm></>}
        </div>}
      </article>;
    })}
    {deferred.length > 0 && <Button variant="ghost" onClick={() => setDeferred([])}>显示本次暂缓的产品（{deferred.length}）</Button>}
  </section>;
}
