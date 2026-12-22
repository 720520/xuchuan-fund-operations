import { RemoteRecordPicker } from "./components/remote-record-picker";
import { BusinessOpeningFields } from "./business-opening-fields";
import { useState, type ReactNode } from "react";
import { Plus, ShieldCheck, Upload } from "lucide-react";
import { Button } from "./components/ui/button";
import { Input } from "./components/ui/input";
import { materialVerificationLabel } from "./material-version";
import { materialBulkSummary } from "./material-bulk";
import {
  api,
  downloadFile,
  post,
  put,
  previousFriday,
  useResource,
  lifecycleLabel,
  type Candidate,
  type ProductCandidateResult,
  type BusinessMatter,
  type Doc,
  type Investor,
  type InvestorBankAccount,
  type LogicalMaterialDetail,
  type MailDetail,
  type MailItem,
  type MaterialBulkResult,
  type Member,
  type Product,
  type Task,
} from "./api";

export function BusinessMatterForm({
  managerId,
  products,
  investors,
  matter,
  initialProductId,
  initialInvestorId,
  initialBusinessType,
  onCreated,
  sourceDocumentId,
  done,
}: {
  managerId: string;
  products: Product[];
  investors: Investor[];
  matter?: BusinessMatter;
  initialProductId?: string;
  initialInvestorId?: string;
  initialBusinessType?: BusinessMatter["business_type"];
  onCreated: (id: string) => void;
  sourceDocumentId?: string;
  done: () => void;
}) {
  const [selectedProduct, setSelectedProduct] = useState(matter?.product_id || initialProductId || "");
  const [selectedShare, setSelectedShare] = useState(matter?.share_id || "");
  const [businessType, setBusinessType] = useState(matter?.business_type || initialBusinessType || "redemption");
  const payload = (form: FormData) => ({
    product_id: val(form, "product_id"),
    investor_id: val(form, "investor_id"),
    share_id: val(form, "share_id") || null,
    business_type: val(form, "business_type"),
    open_date: businessType === "redemption" ? val(form, "open_date") || null : matter?.business_type === businessType ? matter.open_date : null,
    application_date: val(form, "application_date") || null,
    validate_opening_date: val(form, "validate_opening_date") === "true",
    opening_settings_version_id: val(form, "opening_settings_version_id") || null,
    accepted_date: val(form, "accepted_date") || null,
    confirmation_date: val(form, "confirmation_date") || null,
    payment_date: val(form, "payment_date") || null,
    requested_amount: val(form, "requested_amount") || null,
    confirmed_amount: val(form, "confirmed_amount") || null,
    confirmed_shares: val(form, "confirmed_shares") || null,
    fee_amount: val(form, "fee_amount") || null,
    external_business_ref: val(form, "external_business_ref") || null,
    exception_explanation: val(form, "exception_explanation"),
    notes: val(form, "notes"),
  });
  return (
    <ActionForm
      done={done}
      label={matter ? "保存变更" : "保存业务记录"}
      submit={(form) => matter
        ? put(`/business-matters/${matter.id}`, {
            ...payload(form), revision: matter.revision, reason: val(form, "reason"),
          })
        : post<BusinessMatter>(`/managers/${managerId}/business-matters`, {
            ...payload(form),
            source_document_id: sourceDocumentId || null,
            source_document_role: sourceDocumentId ? val(form, "source_document_role") : "other",
          }).then(created => onCreated(created.id))}
    >
      <div className="field-pair">
        <Field label="产品">
          <select name="product_id" required value={selectedProduct} onChange={event => { setSelectedProduct(event.target.value); setSelectedShare(""); }}>
            <option value="" disabled>选择产品</option>
            {products.map((product) => <option key={product.id} value={product.id}>{product.name} · {product.code}</option>)}
          </select>
        </Field>
        <Field label="投资者">
          <select name="investor_id" required defaultValue={matter?.investor_id || initialInvestorId || ""}>
            <option value="">请选择</option>
            {investors.map((investor) => <option key={investor.id} value={investor.id}>{investor.display_name}</option>)}
          </select>
        </Field>
      </div>
      <div className="field-pair">
        <Field label="业务类型">
          <select name="business_type" value={businessType} onChange={event => setBusinessType(event.target.value as BusinessMatter["business_type"])}>
            <option value="subscription">认购</option>
            <option value="purchase">申购</option>
            <option value="redemption">赎回</option>
          </select>
        </Field>
        <Field label="份额类别" hint="选择该产品对应的份额类别，不区分类别时可留空。">
          <select name="share_id" value={selectedShare} onChange={event => setSelectedShare(event.target.value)}>
            <option value="">不细分份额</option>
            {products.filter(product => product.id === selectedProduct).flatMap((product) => product.shares.map((share) => (
              <option key={share.id} value={share.id}>{product.name} · {share.name}</option>
            )))}
          </select>
        </Field>
      </div>
      {businessType !== "redemption" && <Field label="申请日期（选填）">
        <Input name="application_date" type="date" defaultValue={matter?.application_date || ""} />
      </Field>}
      {businessType === "redemption" && <BusinessOpeningFields key={`${selectedProduct}:${selectedShare}`} productId={selectedProduct} shareId={selectedShare} applicationDate={matter?.application_date} openDate={matter?.product_id === selectedProduct && (matter.share_id || "") === selectedShare ? matter.open_date : null} editing={Boolean(matter)} />}
      <div className="opening-section-title confirmation-section-title"><ShieldCheck size={18} /><div><h3>确认材料信息</h3><p>收到确认单后补充，尚未收到可留空。</p></div></div>
      <p className="inline-note">按托管确认材料填写已知信息。尚未收到确认书时，可以只保存产品和投资者，其他信息以后补充。</p>
      <Field label="确认日期（材料载明时填写）"><Input name="confirmation_date" type="date" defaultValue={matter?.confirmation_date || ""} /></Field>
      <div className="field-pair">
        <Field label="确认金额"><Input name="confirmed_amount" inputMode="decimal" defaultValue={matter?.confirmed_amount || ""} /></Field>
        <Field label="确认份额"><Input name="confirmed_shares" inputMode="decimal" defaultValue={matter?.confirmed_shares || ""} /></Field>
      </div>
      <details className="optional-fields">
        <summary>其他信息（选填）</summary>
        <div className="field-pair">
          <Field label="业务编号"><Input name="external_business_ref" maxLength={150} defaultValue={matter?.external_business_ref || ""} /></Field>
          <Field label="费用"><Input name="fee_amount" inputMode="decimal" defaultValue={matter?.fee_amount || ""} /></Field>
        </div>
        <div className="field-pair">
          <Field label="申请金额"><Input name="requested_amount" inputMode="decimal" defaultValue={matter?.requested_amount || ""} /></Field>
          <Field label="受理日期"><Input name="accepted_date" type="date" defaultValue={matter?.accepted_date || ""} /></Field>
        </div>
        <Field label="付款 / 退款日"><Input name="payment_date" type="date" defaultValue={matter?.payment_date || ""} /></Field>
      </details>
      {sourceDocumentId && <Field label="当前资料作为">
        <select name="source_document_role" defaultValue="confirmation">
          <option value="application">申请单</option><option value="acceptance">受理材料</option>
          <option value="confirmation">确认单</option><option value="payment">付款凭证</option>
          <option value="refund">退款凭证</option><option value="other">其他证据</option>
        </select>
      </Field>}
      <details className="optional-fields" open={Boolean(matter?.warnings.length)}><summary>备注与差异说明{matter?.warnings.length ? `（${matter.warnings.length} 项差异）` : "（选填）"}</summary>
      <Field label="差异 / 重复说明" hint="金额、份额不一致或编号、确认材料重复时，完成前必须说明。">
        <textarea name="exception_explanation" maxLength={4000} rows={3} defaultValue={matter?.exception_explanation || ""} />
      </Field>
      <Field label="备注"><textarea name="notes" maxLength={4000} rows={3} defaultValue={matter?.notes || ""} /></Field>
      </details>
      {matter && <Field label="修改说明（更正确认数据时填写）" hint="普通备注和首次补充信息无需填写。"><textarea name="reason" maxLength={2000} rows={2} /></Field>}
    </ActionForm>
  );
}

export function Field({
  label,
  children,
  hint,
}: {
  label: string;
  children: ReactNode;
  hint?: string;
}) {
  return (
    <label className="form-field">
      <span>{label}</span>
      {children}
      {hint && <small>{hint}</small>}
    </label>
  );
}
export function ActionForm({
  children,
  submit,
  done,
  label = "保存",
  disabled = false,
}: {
  children: ReactNode;
  submit: (data: FormData) => Promise<unknown>;
  done: () => void;
  label?: string;
  disabled?: boolean;
}) {
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  return (
    <form
      className="live-form"
      onSubmit={async (e) => {
        e.preventDefault();
        if (busy) return;
        const data = new FormData(e.currentTarget);
        setBusy(true);
        setError("");
        try {
          await submit(data);
          done();
        } catch (e) {
          setError((e as Error).message);
        } finally {
          setBusy(false);
        }
      }}
    >
      <fieldset disabled={busy}>{children}</fieldset>
      {error && (
        <p role="alert" className="form-error">
          {error}
        </p>
      )}
      <div className="form-actions">
        <span>
          <ShieldCheck size={13} />
          操作将记录账号与时间
        </span>
        <Button type="submit" disabled={busy || disabled}>
          {busy ? "正在提交…" : label}
        </Button>
      </div>
    </form>
  );
}
export const val = (f: FormData, name: string) => String(f.get(name) || "").trim();

export function ProductForm({
  managerId,
  candidate,
  documentId,
  filing = false,
  done,
  onCreated,
}: {
  managerId: string;
  candidate?: Candidate;
  documentId?: string;
  filing?: boolean;
  done: () => void;
  onCreated?: (result: ProductCandidateResult) => void;
}) {
  return (
    <ActionForm
      done={done}
      label={candidate ? "确认并加入产品" : filing ? "发起备案" : "创建产品"}
      submit={async (f) => {
        const payload = {
          code: val(f, "code"),
          name: val(f, "name"),
          currency: val(f, "currency"),
          strategy: val(f, "strategy"),
          shares: val(f, "shares")
            .split(/[，,]/)
            .map((s) => s.trim()),
          ...(candidate ? { expected: val(f, "frequency") !== "off", frequency: val(f, "frequency"),
            weekday: Number(val(f, "weekday")), cutoff: val(f, "cutoff") } : {}),
        };
        const result = await post<ProductCandidateResult>(
          documentId
            ? `/documents/${documentId}/confirm-product`
            : `/managers/${managerId}/${filing ? "product-filings" : "products"}`,
          payload,
        );
        onCreated?.(result);
      }}
    >
      {candidate && (
        <p className="inline-note">
          以下信息来自附件，尚未写入台账。请核实产品归属和份额，确认后重新解析原件。
        </p>
      )}
      {filing && (
        <p className="inline-note">
          第一阶段仅记录备案事项和拟设产品信息；完整备案节点暂不启用。备案结束后可一键加入产品台账。
        </p>
      )}
      <Field label="产品全称">
        <Input name="name" defaultValue={candidate?.product_name} required maxLength={200} />
      </Field>
      <div className="field-pair">
        <Field label="产品／备案代码">
          <Input name="code" defaultValue={candidate?.product_code} required maxLength={80} />
        </Field>
        <Field label="币种">
          <select name="currency" defaultValue={candidate?.currency || "CNY"}>
            <option>CNY</option>
            <option>USD</option>
            <option>HKD</option>
          </select>
        </Field>
      </div>
      <Field label="份额类别" hint="多个类别用逗号分隔；名称需与托管材料一致">
        <Input
          name="shares"
          defaultValue={candidate ? candidate.share_class || "" : "A"}
          required
          maxLength={500}
        />
      </Field>
      <Field label="投资策略（选填）">
        <Input name="strategy" maxLength={80} />
      </Field>
      {candidate && <>
        <p className="inline-note">{candidate.source_basis || "附件解析结果"}。份额类别、币种请按原件核对；未提供币种时暂选 CNY。</p>
        <div className="field-pair"><Field label="净值应收频率"><select name="frequency" defaultValue="daily"><option value="daily">每日</option><option value="weekly">每周</option><option value="off">暂不纳入应收</option></select></Field><Field label="截止时间"><Input name="cutoff" type="time" defaultValue="15:00" required /></Field></div>
        <Field label="每周应收日（仅每周模式生效）"><select name="weekday" defaultValue="4">{["周一", "周二", "周三", "周四", "周五", "周六", "周日"].map((label, index) => <option key={index} value={index}>{label}</option>)}</select></Field>
      </>}
      {!filing && !candidate && (
        <p className="inline-note">默认纳入日频应收台账，15:00 截止；管理员可修改频率与应收范围。</p>
      )}
    </ActionForm>
  );
}

function NavFields({
  initialProductId, initialShareId,
  products,
  index = 0,
  task,
  suggestedDate,
}: {
  products: Product[];
  index?: number;
  task?: Task;
  initialProductId?: string; initialShareId?: string;
  suggestedDate?: string;
}) {
  const [selected, setSelected] = useState(task?.product_id || initialProductId || products[0]?.id || "");
  const product = products.find((p) => p.id === selected),
    prefix = `nav${index}-`;
  return (
    <div className="nav-entry">
      <div className="field-pair">
        <Field label="产品">
          <select
            name={prefix + "product_id"}
            required
            value={selected}
            onChange={(e) => setSelected(e.target.value)}
          >
            {products.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="份额类别">
          <select
            name={prefix + "share_id"}
            required
            key={selected}
            defaultValue={task?.share_id || (selected === initialProductId && initialShareId) || product?.shares[0]?.id}
          >
            {product?.shares.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <div className="field-pair">
        <Field
          label="估值日期"
          hint={product?.frequency === "weekly" ? "默认上周五，可按托管材料修改" : undefined}
        >
          <Input
            type="date"
            name={prefix + "valuation_date"}
            required
            key={selected + "-date"}
            defaultValue={
              task?.valuation_date ||
              (product?.frequency === "weekly" ? previousFriday() : suggestedDate || "")
            }
          />
        </Field>
        <Field label="单位净值">
          <Input
            inputMode="decimal"
            name={prefix + "unit_nav"}
            required
            placeholder="请按原件填写"
          />
        </Field>
      </div>
      <div className="field-pair">
        <Field label="累计净值（选填）">
          <Input inputMode="decimal" name={prefix + "accumulated_nav"} />
        </Field>
        <Field label="资产净值（元，选填）">
          <Input inputMode="decimal" name={prefix + "net_assets"} />
        </Field>
      </div>
      <Field label="总份额（选填）">
        <Input inputMode="decimal" name={prefix + "total_shares"} />
      </Field>
    </div>
  );
}

export function NavForm({
  initialProductId, initialShareId,
  managerId,
  products,
  task,
  suggestedDate,
  done,
}: {
  managerId: string;
  products: Product[];
  task?: Task;
  initialProductId?: string; initialShareId?: string;
  suggestedDate?: string;
  done: () => void;
}) {
  const [count, setCount] = useState(1);
  return (
    <ActionForm
      done={done}
      disabled={!products.length}
      label={task ? "补录并完成材料核对" : "保存并校验"}
      submit={(f) => {
        const records = Array.from({ length: count }, (_, i) =>
          Object.fromEntries(
            [
              "product_id",
              "share_id",
              "valuation_date",
              "unit_nav",
              "accumulated_nav",
              "net_assets",
              "total_shares",
            ].map((k) => [k, val(f, `nav${i}-${k}`) || null]),
          ),
        );
        return task
          ? post(`/tasks/${task.id}/complete-material`, {
              revision: task.revision,
              reason: val(f, "reason"),
              complete_material: f.get("complete") === "on",
              records,
            })
          : post(`/managers/${managerId}/nav`, records[0]);
      }}
    >
      <p className="inline-note">
        来源显示当前运营账号，无需二次复核。旧记录不修改；出现同日冲突时请到异常中心选定有效版本。
      </p>
      {Array.from({ length: count }, (_, i) => (
        <NavFields key={i} index={i} initialProductId={initialProductId} initialShareId={initialShareId} products={products} task={task} suggestedDate={suggestedDate} />
      ))}
      {task && (
        <>
          <Button
            type="button"
            variant="outline"
            onClick={() => setCount((c) => c + 1)}
            disabled={count >= 100}
          >
            <Plus />
            增加一条净值
          </Button>
          <Field label="核对结论">
            <textarea name="reason" required maxLength={2000} rows={3} />
          </Field>
          <label className="check-line">
            <input type="checkbox" name="complete" required />
            我已核对原始材料，并补齐该材料涉及的所有净值记录。
          </label>
        </>
      )}
    </ActionForm>
  );
}

export function NavExportForm({
  managerId,
  products,
  initialProductId,
  suggestedDate,
  done,
}: {
  managerId: string;
  products: Product[];
  initialProductId?: string;
  suggestedDate?: string;
  done: () => void;
}) {
  const defaultDate = suggestedDate || previousFriday();
  const [selectedProductIds, setSelectedProductIds] = useState<Set<string>>(
    () =>
      new Set(
        initialProductId && products.some((product) => product.id === initialProductId)
          ? [initialProductId]
          : products.map((product) => product.id),
      ),
  );
  return (
    <ActionForm
      done={done}
      disabled={!products.length || !selectedProductIds.size}
      label="下载 Excel"
      submit={(form) => {
        const startDate = val(form, "start_date");
        const endDate = val(form, "end_date");
        const params = new URLSearchParams({
          start_date: startDate,
          end_date: endDate,
        });
        products.forEach((product) => {
          if (selectedProductIds.has(product.id)) params.append("product_id", product.id);
        });
        return downloadFile(
          `/managers/${managerId}/nav/export?${params.toString()}`,
          `产品净值_${startDate.replaceAll("-", "")}_${endDate.replaceAll("-", "")}.xlsx`,
        );
      }}
    >
      <p className="inline-note">
        导出选定估值日范围内的当前有效版本，并保留来源记录和原件编号便于追溯。
      </p>
      <div className="field-pair">
        <Field label="开始估值日">
          <Input name="start_date" type="date" required defaultValue={defaultDate} />
        </Field>
        <Field label="结束估值日">
          <Input name="end_date" type="date" required defaultValue={defaultDate} />
        </Field>
      </div>
      <Field
        label={`产品范围（已选 ${selectedProductIds.size} / ${products.length} 个）`}
        hint="所选产品的净值会按估值日汇总在同一个工作表中"
      >
        <div className="nav-export-selection-head">
          <span>只显示当前账号有权查看的产品</span>
          <div className="row-actions">
            <Button
              type="button"
              variant="ghost"
              onClick={() => setSelectedProductIds(new Set(products.map((product) => product.id)))}
            >
              全选
            </Button>
            <Button type="button" variant="ghost" onClick={() => setSelectedProductIds(new Set())}>
              清空
            </Button>
          </div>
        </div>
        <div className="material-product-list nav-export-product-list">
          {products.map((product) => (
            <label key={product.id} title={`${product.code} · ${product.name}`}>
              <input
                type="checkbox"
                checked={selectedProductIds.has(product.id)}
                onChange={(event) => {
                  const next = new Set(selectedProductIds);
                  if (event.target.checked) next.add(product.id);
                  else next.delete(product.id);
                  setSelectedProductIds(next);
                }}
              />
              <span>{product.code} · {product.name}</span>
            </label>
          ))}
        </div>
      </Field>
    </ActionForm>
  );
}

export { SimpleUpload as UploadForm } from "./components/simple-upload";

export function BulkUploadForm({
  managerId,
  products,
  investors,
  onSaved,
  done,
}: {
  managerId: string;
  products: Product[];
  investors: Investor[];
  onSaved: () => void;
  done: () => void;
}) {
  const [names, setNames] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<MaterialBulkResult | null>(null);
  return (
    <form
      className="live-form bulk-upload-form"
      onSubmit={async (event) => {
        event.preventDefault();
        if (busy) return;
        const data = new FormData(event.currentTarget);
        const businessIds = String(data.get("business_ids_text") || "")
          .split(/[，,\n]/)
          .map((value) => value.trim())
          .filter(Boolean);
        data.delete("business_ids_text");
        businessIds.forEach((value) => data.append("business_ids", value));
        setBusy(true);
        setError("");
        try {
          setResult(await api<MaterialBulkResult>(`/managers/${managerId}/documents/bulk`, {
            method: "POST",
            body: data,
          }));
          onSaved();
        } catch (caught) {
          setError((caught as Error).message);
        } finally {
          setBusy(false);
        }
      }}
    >
      <fieldset disabled={busy || Boolean(result)}>
        <input type="hidden" name="manager_scope" value="true" />
        <label className="live-dropzone">
          <Upload size={27} />
          <strong>{names.length ? `已选择 ${names.length} 个文件` : "选择一批资料"}</strong>
          <span>{names.slice(0, 3).join("、") || "每批最多 100 个文件，单份上限 25 MiB"}</span>
          <input
            type="file"
            name="files"
            multiple
            required
            onChange={(event) => setNames(Array.from(event.target.files || []).map((file) => file.name))}
          />
        </label>
        <div className="form-grid two">
          <Field label="统一资料类别">
            <select name="category" defaultValue="other">
              <option value="other">其他资料</option>
              <option value="contract">合同与协议</option>
              <option value="investor_qualification">投资者准入与适当性</option>
              <option value="subscription_redemption">认申购与赎回材料</option>
              <option value="filing">产品备案与变更</option>
              <option value="custody_account">托管及账户材料</option>
              <option value="periodic_report">定期报告</option>
              <option value="risk_compliance">风险与合规通知</option>
              <option value="operation_evidence">运营处理凭证</option>
              <option value="nav_valuation">净值与估值</option>
            </select>
          </Field>
          <Field label="资料类型">
            <Input name="material_type" maxLength={50} placeholder="如 institution_certificate" />
          </Field>
          <Field label="核验状态">
            <select name="verification_status" defaultValue="pending_verification">
              <option value="pending_verification">待核验</option>
              <option value="valid">有效</option>
              <option value="expired">过期</option>
              <option value="disabled">停用</option>
            </select>
          </Field>
          <Field label="敏感级别">
            <select name="sensitivity" defaultValue="standard">
              <option value="standard">普通业务资料</option>
              <option value="investor_sensitive">投资者敏感资料</option>
            </select>
          </Field>
          <Field label="有效期开始"><Input type="date" name="valid_from" /></Field>
          <Field label="有效期结束"><Input type="date" name="valid_until" /></Field>
        </div>
        <Field label="关联产品">
          <div className="material-product-list">
            {products.map((product) => (
              <label key={product.id}><input type="checkbox" name="product_ids" value={product.id} />{product.code} · {product.name}</label>
            ))}
          </div>
        </Field>
        {investors.length > 0 && (
          <Field label="关联投资者">
            <div className="material-product-list">
              {investors.map((investor) => (
                <label key={investor.id}><input type="checkbox" name="investor_ids" value={investor.id} />{investor.display_name}</label>
              ))}
            </div>
          </Field>
        )}
        <Field label="业务标识" hint="多个标识用逗号或换行分隔；业务事项实体将在阶段三接入。">
          <Input name="business_ids_text" maxLength={1000} />
        </Field>
      </fieldset>
      {error && <p role="alert" className="form-error">{error}</p>}
      {result && (
        <div className="bulk-result" role="status">
          <strong>本批处理完成</strong>
          <p>{materialBulkSummary(result.summary)}</p>
          <ul>{result.results.map((item, index) => <li key={`${item.filename}-${index}`} data-status={item.status}>{item.filename}：{item.message}</li>)}</ul>
        </div>
      )}
      <div className="form-actions">
        <span><ShieldCheck size={13} />每个文件独立处理并留痕</span>
        {result ? <Button type="button" onClick={done}>完成</Button> : <Button type="submit" disabled={busy}>{busy ? "正在逐份归档…" : "开始批量归档"}</Button>}
      </div>
    </form>
  );
}

export function MaterialForm({
  document,
  products,
  investors,
  done,
}: {
  document: Doc;
  products: Product[];
  investors: Investor[];
  done: () => void;
}) {
  const linked = new Set(
    document.logical_product_ids || document.product_ids ||
      document.products?.map((product) => product.id) ||
      (document.product_id ? [document.product_id] : []),
  );
  const linkedInvestors = new Set(document.logical_investor_ids || document.investor_ids || []);
  const linkedAccounts = new Set(document.account_ids || []);
  const detailState = useResource<LogicalMaterialDetail>(
    document.logical_material_id ? `/logical-materials/${document.logical_material_id}` : null,
    0,
  );
  const logicalDetail = detailState.data;
  const inferredCategory =
    document.category ||
    document.metadata_json.material_category ||
    (document.source === "lifecycle_material"
      ? "operation_evidence"
      : document.job?.status === "completed" &&
          (document.job.result.record_count || document.job.result.record_ids?.length)
        ? "nav_valuation"
        : "");
  const [category, setCategory] = useState(inferredCategory);
  const [sensitivity, setSensitivity] = useState<"standard" | "investor_sensitive">(
    document.sensitivity || (linkedInvestors.size ? "investor_sensitive" : "standard"),
  );
  const versionStatus = document.stored_verification_status || document.verification_status || "pending_verification";
  return (
    <>
    <ActionForm
      done={done}
      label="确认整理结果"
      submit={(form) =>
        put(`/documents/${document.id}/material`, {
          revision: document.material_revision || 0,
          logical_revision: document.logical_revision || 0,
          version_revision: document.version_revision || 0,
          canonical_name: val(form, "canonical_name") || null,
          category: val(form, "category"),
          material_type: val(form, "material_type") || null,
          title: val(form, "title") || null,
          business_date: val(form, "business_date") || null,
          period_start: val(form, "period_start") || null,
          period_end: val(form, "period_end") || null,
          product_ids: form.getAll("product_ids").map(String),
          investor_ids: form.getAll("investor_ids").map(String),
          account_ids: form.getAll("account_ids").map(String),
          business_ids: val(form, "business_ids").split(/[\s，,]+/).filter(Boolean),
          manager_scope: form.get("manager_scope") === "on",
          valid_from: val(form, "valid_from") || null,
          valid_until: val(form, "valid_until") || null,
          verification_status: val(form, "verification_status"),
          sensitivity: val(form, "sensitivity"),
          notes: val(form, "notes"),
          confirmed: form.get("confirmed") === "on",
        })
      }
    >
      <p className="inline-note">
        逻辑资料可被多个场景复用；分类、关联和有效期与不可变原件分开保存。
      </p>
      <Field label="逻辑资料名称" hint="同一资料换版后仍使用这个名称">
        <Input
          name="canonical_name"
          required
          maxLength={500}
          defaultValue={document.canonical_name || document.title || document.filename}
        />
      </Field>
      <Field label="资料标题" hint="用于资料中心展示，不修改原文件名">
        <Input
          name="title"
          maxLength={500}
          defaultValue={document.title || document.metadata_json.subject || ""}
          placeholder={document.filename}
        />
      </Field>
      <Field label="资料类别">
        <select
          name="category"
          required
          value={category}
          onChange={(event) => {
            setCategory(event.target.value);
            if (["investor_qualification", "subscription_redemption"].includes(event.target.value)) {
              setSensitivity("investor_sensitive");
            }
          }}
        >
          <option value="" disabled>请选择资料类别</option>
          <option value="nav_valuation">净值与估值</option>
          <option value="contract">合同与协议</option>
          <option value="investor_qualification">投资者准入与适当性</option>
          <option value="subscription_redemption">认申购与赎回材料</option>
          <option value="filing">产品备案与变更</option>
          <option value="custody_account">托管及账户材料</option>
          <option value="periodic_report">定期报告</option>
          <option value="risk_compliance">风险与合规通知</option>
          <option value="operation_evidence">运营处理凭证</option>
          <option value="other">其他资料</option>
        </select>
      </Field>
      <Field label="资料具体类型" hint="用于适当性清单和后续自动归档；不确定时可留空">
        <select name="material_type" defaultValue={document.material_type || ""}>
          <option value="">暂不细分</option>
          <optgroup label="投资者通用资料">
            <option value="qualified_investor_commitment">合格投资者承诺函</option>
            <option value="risk_questionnaire">风险测评问卷</option>
            <option value="investor_information_form">投资者信息表</option>
            <option value="identity_front">身份证正面</option>
            <option value="identity_back">身份证反面</option>
            <option value="identity_document">其他身份证明</option>
            <option value="asset_proof">资产规模／收入证明</option>
            <option value="tax_declaration">税收身份声明</option>
            <option value="professional_investor_proof">专业投资者证明</option>
            <option value="institution_certificate">机构证明材料</option>
            <option value="representative_identity">法人／经办人证明</option>
            <option value="authorization">授权文件</option>
            <option value="product_filing_certificate">产品备案证明</option>
            <option value="bank_account_proof">银行账户证明</option>
            <option value="special_object_confirmation">特定对象确认材料</option>
          </optgroup>
          <optgroup label="产品业务资料">
            <option value="contract">合同</option>
            <option value="risk_disclosure">风险揭示书</option>
            <option value="supplemental_agreement">补充协议</option>
            <option value="subscription_form">认申购申请</option>
            <option value="redemption_form">赎回申请</option>
            <option value="share_confirmation">份额确认单</option>
            <option value="position_statement">投资者持仓表</option>
            <option value="dividend_notice">分红确认／通知</option>
            <option value="double_recording">双录资料</option>
            <option value="cooling_off_callback">冷静期回访</option>
            <option value="transfer_voucher">划款凭证</option>
            <option value="custom">其他细类</option>
          </optgroup>
        </select>
      </Field>
      <Field label="关联投资者" hint="可多选；姓名相同但身份未核实时不要直接合并">
        <div className="material-product-list">
          {investors.length ? investors.map((investor) => (
            <label key={investor.id}>
              <input
                type="checkbox"
                name="investor_ids"
                value={investor.id}
                defaultChecked={linkedInvestors.has(investor.id)}
                onChange={(event) => {
                  if (event.target.checked) setSensitivity("investor_sensitive");
                }}
              />
              <span>{investor.display_name}</span>
            </label>
          )) : <small>尚未建立投资者，可先到投资者资料页面登记</small>}
        </div>
      </Field>
      <Field label="适用范围" hint="管理人通用可与多个产品、投资者或账户同时勾选">
        <label className="check-line">
          <input type="checkbox" name="manager_scope" defaultChecked={document.manager_scope ?? (!linked.size && !linkedInvestors.size)} />
          管理人通用资料
        </label>
      </Field>
      <Field label="敏感级别">
        <select name="sensitivity" value={sensitivity} onChange={(event) => setSensitivity(event.target.value as "standard" | "investor_sensitive")}>
          <option value="standard">普通业务资料</option>
          <option value="investor_sensitive">投资者敏感资料</option>
        </select>
      </Field>
      <Field label="关联产品" hint="可多选；不确定时可以暂不关联">
        <div className="material-product-list">
          {products.length ? products.map((product) => (
            <label key={product.id}>
              <input
                type="checkbox"
                name="product_ids"
                value={product.id}
                defaultChecked={linked.has(product.id)}
              />
              <span>{product.name}</span>
            </label>
          )) : <small>当前没有可关联产品</small>}
        </div>
      </Field>
      <Field label="关联账户" hint="账户证明可同时作为投资者资料复用">
        <div className="material-product-list">
          {investors.flatMap((investor) => (investor.bank_accounts || []).map((account) => (
            <label key={account.id}>
              <input type="checkbox" name="account_ids" value={account.id} defaultChecked={linkedAccounts.has(account.id)} />
              <span>{investor.display_name} · {account.bank_name} · {account.account_number_masked}</span>
            </label>
          )))}
          {!investors.some((investor) => investor.bank_accounts?.length) && <small>尚无可关联账户</small>}
        </div>
      </Field>
      <Field label="单笔业务标识（选填）" hint="阶段三建立业务事项后会换为可选列表；多个标识用逗号分隔">
        <Input name="business_ids" maxLength={1000} defaultValue={(document.business_ids || []).join("，")} />
      </Field>
      <div className="field-pair">
        <Field label="版本有效期开始">
          <Input name="valid_from" type="date" defaultValue={document.valid_from || ""} />
        </Field>
        <Field label="版本有效期结束">
          <Input name="valid_until" type="date" defaultValue={document.valid_until || ""} />
        </Field>
      </div>
      <Field label="版本状态" hint="超过有效期的“有效”版本会实时显示为过期">
        <select name="verification_status" defaultValue={versionStatus}>
          <option value="pending_verification">待核验</option>
          <option value="valid">有效</option>
          <option value="expired">过期</option>
          <option value="disabled">停用</option>
        </select>
      </Field>
      <div className="field-pair">
        <Field label="业务日期（选填）">
          <Input name="business_date" type="date" defaultValue={document.business_date || ""} />
        </Field>
        <Field label="资料期间开始（选填）">
          <Input name="period_start" type="date" defaultValue={document.period_start || ""} />
        </Field>
      </div>
      <Field label="资料期间结束（选填）">
        <Input name="period_end" type="date" defaultValue={document.period_end || ""} />
      </Field>
      <Field label="整理说明（选填）">
        <textarea name="notes" maxLength={2000} rows={3} defaultValue={document.notes || ""} />
      </Field>
      <p className="inline-note">
        “净值与估值”会进入净值解析；其他类别只保存整理结果和原件关系。
      </p>
      <label className="check-line">
        <input type="checkbox" name="confirmed" required />
        我已核对资料类别、日期和产品关系。
      </label>
    </ActionForm>
    {document.logical_material_id && (
      <section className="material-version-panel">
        <h3 className="form-section-title">原件版本</h3>
        {detailState.error && <p role="alert" className="form-error">{detailState.error}</p>}
        {logicalDetail?.versions.map((version) => (
          <div className="material-version-row" key={version.id}>
            <span><strong>V{version.version_no}</strong> {version.filename}</span>
            <small>{materialVerificationLabel(version.verification_status)} · {version.valid_from || "起始日未设"} 至 {version.valid_until || "长期/待补"} · SHA-256 {version.sha256.slice(0, 12)}…</small>
          </div>
        ))}
        <ActionForm
          done={done}
          label="归档为新版本"
          disabled={!logicalDetail}
          submit={(form) => {
            form.set("logical_revision", String(logicalDetail?.revision || document.logical_revision || 0));
            form.set("source_type", "manual_upload");
            return api(`/logical-materials/${document.logical_material_id}/versions`, { method: "POST", body: form });
          }}
        >
          <p className="inline-note">新原件会追加为下一版，不改写上述任何历史原件或引用。</p>
          <label className="live-dropzone">
            <Upload size={24} />
            <strong>选择新版原件</strong>
            <span>单份上限 25 MiB · 默认待核验</span>
            <input type="file" name="file" required />
          </label>
          <div className="field-pair">
            <Field label="新版有效期开始"><Input name="valid_from" type="date" /></Field>
            <Field label="新版有效期结束"><Input name="valid_until" type="date" /></Field>
          </div>
          <Field label="新版状态">
            <select name="verification_status" defaultValue="pending_verification">
              <option value="pending_verification">待核验</option>
              <option value="valid">有效</option>
            </select>
          </Field>
        </ActionForm>
      </section>
    )}
    </>
  );
}

function InvestorSource({ name, label, managerId, investor, initialId, documents }: {
  name: string; label: string; managerId: string; investor?: Investor;
  initialId?: string | null; documents: Doc[];
}) {
  // Preserve the existing evidence even before the first page arrives, or when
  // it is older than that page. Only an explicit change may replace or clear it.
  type Source = Pick<Doc, "id" | "filename" | "title">;
  const [replacement, setReplacement] = useState<Source | null>();
  const original = initialId ? documents.find(doc => doc.id === initialId)
    || { id: initialId, filename: "已关联原件 · " + initialId.slice(0, 8) } : undefined;
  const selected = replacement === undefined ? original : replacement || undefined;
  const path = `/managers/${managerId}/documents?sensitivity=investor_sensitive&file_kind=all`
    + (investor ? `&investor_id=${encodeURIComponent(investor.id)}` : "");
  return <div className="form-field">
    <span>{label}</span>
    <RemoteRecordPicker<Source> path={path} name={name} label={label} revision={0}
      initialRecord={selected} onSelect={setReplacement} required={false} format={doc => doc.title || doc.filename} />
    <div className="row-actions">
      {selected && <Button type="button" size="sm" variant="ghost" onClick={() => setReplacement(null)}>解除关联</Button>}
      {replacement !== undefined && <Button type="button" size="sm" variant="ghost" onClick={() => setReplacement(undefined)}>撤销选择</Button>}
    </div>
  </div>;
}

export function InvestorForm({
  managerId,
  investor,
  products,
  documents,
  done,
}: {
  managerId: string;
  investor?: Investor;
  products: Product[];
  documents: Doc[];
  done: () => void;
}) {
  const linked = new Set(investor?.product_ids || []);
  const [investorType, setInvestorType] = useState<Investor["investor_type"]>(investor?.investor_type || "individual");
  const [suitabilityClass, setSuitabilityClass] = useState<NonNullable<Investor["suitability_class"]>>(investor?.suitability_class || "unknown");
  const nullable = (form: FormData, name: string) => val(form, name) || null;
  return (
    <ActionForm
      done={done}
      label={investor ? "保存投资者信息" : "建立投资者"}
      submit={(form) => {
        const payload = {
          revision: investor?.revision || 0,
          investor_type: val(form, "investor_type"),
          display_name: val(form, "display_name"),
          suitability_class: val(form, "suitability_class"),
          professional_investor_type: nullable(form, "professional_investor_type"),
          certificate_type: nullable(form, "certificate_type"),
          certificate_number: nullable(form, "certificate_number"),
          clear_certificate_number: form.get("clear_certificate_number") === "on",
          certificate_valid_until: nullable(form, "certificate_valid_until"),
          nationality_or_region: nullable(form, "nationality_or_region"),
          contact_email: nullable(form, "contact_email"),
          contact_phone: nullable(form, "contact_phone"),
          specific_object_status: val(form, "specific_object_status"),
          specific_object_confirmed_at: nullable(form, "specific_object_confirmed_at"),
          risk_level: nullable(form, "risk_level"),
          risk_assessed_at: nullable(form, "risk_assessed_at"),
          risk_expires_at: nullable(form, "risk_expires_at"),
          qualified_material_status: val(form, "qualified_material_status"),
          qualified_material_from: nullable(form, "qualified_material_from"),
          qualified_material_until: nullable(form, "qualified_material_until"),
          profile_source_document_id: nullable(form, "profile_source_document_id"),
          suitability_source_document_id: nullable(form, "suitability_source_document_id"),
          status: val(form, "status"),
          source: val(form, "source"),
          product_ids: form.getAll("product_ids").map(String),
          notes: val(form, "notes"),
          correction_reason: nullable(form, "correction_reason"),
        };
        return investor
          ? put(`/investors/${investor.id}`, payload)
          : post(`/managers/${managerId}/investors`, payload);
      }}
    >
      <p className="inline-note">字段保存当前有效信息，来源原件保留在资料中心。相同姓名不会自动合并。</p>
      <h3 className="form-section-title">主体基本信息</h3>
      <Field label="投资者名称">
        <Input name="display_name" required maxLength={200} defaultValue={investor?.display_name || ""} />
      </Field>
      <div className="field-pair">
        <Field label="投资者类型">
          <select name="investor_type" value={investorType} onChange={(event) => setInvestorType(event.target.value as Investor["investor_type"])}>
            <option value="individual">个人投资者</option>
            <option value="institution">机构投资者</option>
            <option value="fund_product">私募基金产品</option>
            <option value="asset_management">资管计划</option>
            <option value="manager_co_investment">管理人跟投</option>
            <option value="other">其他</option>
          </select>
        </Field>
        <Field label="核对状态">
          <select name="status" defaultValue={investor?.status || "pending"}>
            <option value="pending">待核对</option>
            <option value="confirmed">已核对</option>
            <option value="historical">历史投资者</option>
          </select>
        </Field>
      </div>
      <div className="field-pair">
        <Field label="证件类型">
          <Input name="certificate_type" maxLength={50} defaultValue={investor?.certificate_type || ""} placeholder={investorType === "individual" ? "身份证" : "统一社会信用代码"} />
        </Field>
        <Field label="证件号码" hint={investor?.certificate_number_masked ? `当前：${investor.certificate_number_masked}；留空保持不变` : "保存后只显示掩码"}>
          <Input name="certificate_number" minLength={4} maxLength={100} autoComplete="off" />
        </Field>
      </div>
      {investor?.certificate_number_masked && (
        <label className="check-line"><input type="checkbox" name="clear_certificate_number" />清除已保存的证件号码</label>
      )}
      <div className="field-pair">
        <Field label="证件有效期"><Input name="certificate_valid_until" type="date" defaultValue={investor?.certificate_valid_until || ""} /></Field>
        <Field label="国籍／注册地"><Input name="nationality_or_region" maxLength={100} defaultValue={investor?.nationality_or_region || ""} /></Field>
      </div>
      <div className="field-pair">
        <Field label="联系邮箱"><Input name="contact_email" type="email" maxLength={254} defaultValue={investor?.contact_email || ""} /></Field>
        <Field label="联系电话"><Input name="contact_phone" maxLength={50} defaultValue={investor?.contact_phone || ""} /></Field>
      </div>
      <h3 className="form-section-title">适当性信息</h3>
      <div className="field-pair">
        <Field label="适当性分类">
          <select name="suitability_class" value={suitabilityClass} onChange={(event) => setSuitabilityClass(event.target.value as NonNullable<Investor["suitability_class"]>)}>
            <option value="unknown">待确认</option>
            <option value="ordinary">普通投资者</option>
            <option value="professional">专业投资者</option>
          </select>
        </Field>
        <Field label="专业投资者类型">
          <Input name="professional_investor_type" maxLength={100} disabled={suitabilityClass !== "professional"} defaultValue={investor?.professional_investor_type || ""} placeholder="仅专业投资者填写" />
        </Field>
      </div>
      <div className="field-pair">
        <Field label="风险等级"><Input name="risk_level" maxLength={30} defaultValue={investor?.risk_level || ""} placeholder="如 C4" /></Field>
        <Field label="特定对象确认状态">
          <select name="specific_object_status" defaultValue={investor?.specific_object_status || "unknown"}>
            <option value="unknown">待确认</option><option value="pending">处理中</option><option value="confirmed">已确认</option><option value="expired">已失效</option><option value="not_applicable">不适用</option>
          </select>
        </Field>
      </div>
      <div className="field-pair">
        <Field label="风险测评日期"><Input name="risk_assessed_at" type="date" defaultValue={investor?.risk_assessed_at || ""} /></Field>
        <Field label="风险测评到期日"><Input name="risk_expires_at" type="date" defaultValue={investor?.risk_expires_at || ""} /></Field>
      </div>
      <div className="field-pair">
        <Field label="特定对象确认日期"><Input name="specific_object_confirmed_at" type="date" defaultValue={investor?.specific_object_confirmed_at || ""} /></Field>
        <Field label="合格材料状态">
          <select name="qualified_material_status" defaultValue={investor?.qualified_material_status || "unknown"}>
            <option value="unknown">待确认</option><option value="missing">缺失</option><option value="valid">有效</option><option value="expired">已到期</option><option value="not_applicable">不适用</option>
          </select>
        </Field>
      </div>
      <div className="field-pair">
        <Field label="合格材料建立日期"><Input name="qualified_material_from" type="date" defaultValue={investor?.qualified_material_from || ""} /></Field>
        <Field label="合格材料到期日"><Input name="qualified_material_until" type="date" defaultValue={investor?.qualified_material_until || ""} /></Field>
      </div>
      <h3 className="form-section-title">字段来源</h3>
      <div className="field-pair">
        <InvestorSource name="profile_source_document_id" label="基础信息来源原件" managerId={managerId} investor={investor} initialId={investor?.profile_source_document_id} documents={documents} />
        <InvestorSource name="suitability_source_document_id" label="适当性信息来源原件" managerId={managerId} investor={investor} initialId={investor?.suitability_source_document_id} documents={documents} />
      </div>
      <Field label="信息来源">
        <select name="source" defaultValue={investor?.source || "manual"}>
          <option value="manual">人工登记</option>
          <option value="directory_reference">待整理目录索引</option>
          <option value="material">已归档材料</option>
        </select>
      </Field>
      <Field label="关联产品" hint="只选择有已确认交易、实际持仓或管理员核实依据的产品">
        <div className="material-product-list">
          {products.length ? products.map((product) => (
            <label key={product.id}>
              <input type="checkbox" name="product_ids" value={product.id} defaultChecked={linked.has(product.id)} />
              <span>{product.name}</span>
            </label>
          )) : <small>当前没有可关联产品</small>}
        </div>
      </Field>
      <Field label="核对说明（选填）">
        <textarea name="notes" maxLength={2000} rows={4} defaultValue={investor?.notes || ""} />
      </Field>
      {investor && (
        <Field label="本次更正原因" hint="修改前后内容、账号、时间和原因都会保留在业务留痕中">
          <textarea name="correction_reason" required maxLength={500} rows={2} placeholder="例如：核对托管份额表后解除错误产品关联" />
        </Field>
      )}
    </ActionForm>
  );
}

export function InvestorBankAccountForm({
  investor,
  account,
  products,
  documents,
  done,
}: {
  investor: Investor;
  account?: InvestorBankAccount;
  products: Product[];
  documents: Doc[];
  done: () => void;
}) {
  const linked = new Set(account?.product_ids || []);
  return (
    <ActionForm
      done={done}
      label={account ? "保存银行账户" : "新增银行账户"}
      submit={(form) => {
        const payload = {
          revision: account?.revision || 0,
          account_name: val(form, "account_name"),
          account_number: val(form, "account_number") || null,
          bank_name: val(form, "bank_name"),
          branch_name: val(form, "branch_name"),
          currency: val(form, "currency") || "CNY",
          status: val(form, "status"),
          source_document_id: val(form, "source_document_id") || null,
          product_ids: form.getAll("product_ids").map(String),
        };
        return account
          ? put(`/investor-bank-accounts/${account.id}`, payload)
          : post(`/investors/${investor.id}/bank-accounts`, payload);
      }}
    >
      <p className="inline-note">账号加密保存，页面和接口只返回掩码。停用账户后仍保留历史记录。</p>
      <div className="field-pair">
        <Field label="户名"><Input name="account_name" required maxLength={200} defaultValue={account?.account_name || investor.display_name} /></Field>
        <Field label="账号" hint={account ? `当前：${account.account_number_masked}；留空保持不变` : "保存后只显示掩码"}>
          <Input name="account_number" required={!account} minLength={4} maxLength={100} autoComplete="off" />
        </Field>
      </div>
      <div className="field-pair">
        <Field label="银行"><Input name="bank_name" required maxLength={200} defaultValue={account?.bank_name || ""} /></Field>
        <Field label="开户行"><Input name="branch_name" maxLength={300} defaultValue={account?.branch_name || ""} /></Field>
      </div>
      <div className="field-pair">
        <Field label="币种"><Input name="currency" required minLength={3} maxLength={10} defaultValue={account?.currency || "CNY"} /></Field>
        <Field label="状态"><select name="status" defaultValue={account?.status || "active"}><option value="active">有效</option><option value="inactive">停用</option></select></Field>
      </div>
      <InvestorSource name="source_document_id" label="账户证明原件" managerId={investor.manager_id} investor={investor} initialId={account?.source_document_id} documents={documents} />
      <Field label="适用产品" hint="不选择表示该账户暂未限定产品">
        <div className="material-product-list">{products.map((product) => <label key={product.id}><input type="checkbox" name="product_ids" value={product.id} defaultChecked={linked.has(product.id)} /><span>{product.name}</span></label>)}</div>
      </Field>
    </ActionForm>
  );
}

export function InvestorShareEventForm({
  investor,
  investors,
  products,
  sourceMail,
  done,
}: {
  investor?: Investor;
  investors: Investor[];
  products: Product[];
  sourceMail?: MailItem;
  done: () => void;
}) {
  const initialInvestorId = investor?.id || "";
  const initialProductId = sourceMail?.products[0]?.id || investor?.product_ids[0] || "";
  const [productId, setProductId] = useState(initialProductId);
  const [stage, setStage] = useState("notice");
  const mailState = useResource<MailDetail>(sourceMail ? `/mail-items/${sourceMail.id}` : null, sourceMail?.revision || 0);
  const product = products.find((entry) => entry.id === productId);
  const nullable = (form: FormData, name: string) => val(form, name) || null;
  return (
    <ActionForm
      done={done}
      label={stage === "confirmation" && sourceMail ? "按邮件数据保存并入账" : "保存份额信息"}
      submit={(form) => post(`/investors/${val(form, "investor_id")}/share-events`, {
        product_id: val(form, "product_id"),
        share_id: nullable(form, "share_id"),
        event_type: val(form, "event_type"),
        evidence_stage: val(form, "evidence_stage"),
        application_date: nullable(form, "application_date"),
        confirmation_date: nullable(form, "confirmation_date"),
        effective_date: nullable(form, "effective_date"),
        requested_amount: nullable(form, "requested_amount"),
        confirmed_amount: nullable(form, "confirmed_amount"),
        units_delta: nullable(form, "units_delta"),
        unit_nav: nullable(form, "unit_nav"),
        fee_amount: nullable(form, "fee_amount"),
        balance_after: nullable(form, "balance_after"),
        business_ref: nullable(form, "business_ref"),
        source_mail_item_id: sourceMail?.id || null,
        source_document_id: nullable(form, "source_document_id"),
        supersedes_event_id: null,
        notes: val(form, "notes"),
      })}
    >
      {sourceMail && <p className="inline-note"><strong>来源邮件：</strong>{sourceMail.title}<br />邮件和附件只作为来源依据，不会被移动、删除或改变状态。</p>}
      <div className="field-pair">
        <Field label="投资者">
          <select name="investor_id" required defaultValue={initialInvestorId}>
            <option value="" disabled>请选择投资者</option>
            {investors.map((entry) => <option key={entry.id} value={entry.id}>{entry.display_name}</option>)}
          </select>
        </Field>
        <Field label="产品">
          <select name="product_id" required value={productId} onChange={(event) => setProductId(event.target.value)}>
            <option value="" disabled>请选择产品</option>
            {products.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}</option>)}
          </select>
        </Field>
      </div>
      <div className="field-pair">
        <Field label="份额类别">
          <select name="share_id" defaultValue="">
            <option value="">未细分／邮件未提供</option>
            {(product?.shares || []).map((share) => <option key={share.id} value={share.id}>{share.name}</option>)}
          </select>
        </Field>
        <Field label="业务类型">
          <select name="event_type" required defaultValue="subscription">
            <option value="subscription">申购</option>
            <option value="additional_subscription">追加申购</option>
            <option value="redemption">赎回</option>
            <option value="full_redemption">全部赎回</option>
            <option value="cash_dividend">现金分红</option>
            <option value="dividend_reinvestment">红利再投资</option>
            <option value="transfer">份额转让</option>
            <option value="adjustment">其他调整</option>
          </select>
        </Field>
      </div>
      <Field label="材料阶段" hint="正式确认邮件字段完整时自动计入持仓；其他阶段只作留痕。">
        <select name="evidence_stage" value={stage} onChange={(event) => setStage(event.target.value)}>
          <option value="notice">仅通知</option>
          <option value="application">申请材料</option>
          <option value="accepted">托管已受理</option>
          <option value="confirmation">正式确认</option>
        </select>
      </Field>
      <div className="field-pair">
        <Field label="申请日"><Input name="application_date" type="date" /></Field>
        <Field label="确认日"><Input name="confirmation_date" type="date" required={stage === "confirmation"} /></Field>
      </div>
      <div className="field-pair">
        <Field label="生效日"><Input name="effective_date" type="date" /></Field>
        <Field label="业务编号"><Input name="business_ref" maxLength={150} /></Field>
      </div>
      <h3 className="form-section-title">邮件中的数值</h3>
      <div className="field-pair">
        <Field label="申请金额"><Input name="requested_amount" inputMode="decimal" /></Field>
        <Field label="确认金额"><Input name="confirmed_amount" inputMode="decimal" /></Field>
      </div>
      <div className="field-pair">
        <Field label="份额变动" hint="赎回填写负数"><Input name="units_delta" inputMode="decimal" /></Field>
        <Field label="确认后份额"><Input name="balance_after" inputMode="decimal" /></Field>
      </div>
      <div className="field-pair">
        <Field label="确认净值"><Input name="unit_nav" inputMode="decimal" /></Field>
        <Field label="手续费"><Input name="fee_amount" inputMode="decimal" /></Field>
      </div>
      {sourceMail && (
        <Field label="确认依据附件" hint="可留空；原始邮件仍会自动关联。">
          <select name="source_document_id" defaultValue="">
            <option value="">仅关联邮件原件</option>
            {(mailState.data?.attachments || []).map((attachment) => <option key={attachment.id} value={attachment.id}>{attachment.filename}</option>)}
          </select>
        </Field>
      )}
      <Field label="整理说明"><textarea name="notes" maxLength={2000} rows={3} /></Field>
      <p className="inline-note">系统以来源邮件为依据。只有缺少邮件、日期或关键份额字段时才进入异常中心；通知、申请和受理材料不会改变当前份额。</p>
    </ActionForm>
  );
}

export function InvestorPositionSnapshotForm({
  investor,
  investors,
  products,
  sourceMail,
  done,
}: {
  investor?: Investor;
  investors: Investor[];
  products: Product[];
  sourceMail?: MailItem;
  done: () => void;
}) {
  const initialProductId = sourceMail?.products[0]?.id || investor?.product_ids[0] || "";
  const [productId, setProductId] = useState(initialProductId);
  const mailState = useResource<MailDetail>(sourceMail ? `/mail-items/${sourceMail.id}` : null, sourceMail?.revision || 0);
  const product = products.find((entry) => entry.id === productId);
  return (
    <ActionForm
      done={done}
      label="保存持仓快照"
      submit={(form) => post(`/investors/${val(form, "investor_id")}/position-snapshots`, {
        product_id: val(form, "product_id"),
        share_id: val(form, "share_id") || null,
        as_of_date: val(form, "as_of_date"),
        units: val(form, "units"),
        source_mail_item_id: sourceMail?.id || null,
        source_document_id: val(form, "source_document_id") || null,
        notes: val(form, "notes"),
      })}
    >
      {sourceMail && <p className="inline-note"><strong>来源邮件：</strong>{sourceMail.title}</p>}
      <div className="field-pair">
        <Field label="投资者"><select name="investor_id" required defaultValue={investor?.id || ""}><option value="" disabled>请选择投资者</option>{investors.map((entry) => <option key={entry.id} value={entry.id}>{entry.display_name}</option>)}</select></Field>
        <Field label="产品"><select name="product_id" required value={productId} onChange={(event) => setProductId(event.target.value)}><option value="" disabled>请选择产品</option>{products.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}</option>)}</select></Field>
      </div>
      <Field label="份额类别"><select name="share_id" defaultValue=""><option value="">未细分</option>{(product?.shares || []).map((share) => <option key={share.id} value={share.id}>{share.name}</option>)}</select></Field>
      <div className="field-pair">
        <Field label="快照日期"><Input name="as_of_date" type="date" required /></Field>
        <Field label="托管确认份额"><Input name="units" inputMode="decimal" required /></Field>
      </div>
      {sourceMail && <Field label="持仓依据附件"><select name="source_document_id" defaultValue=""><option value="">仅关联邮件原件</option>{(mailState.data?.attachments || []).map((attachment) => <option key={attachment.id} value={attachment.id}>{attachment.filename}</option>)}</select></Field>}
      <Field label="核对说明"><textarea name="notes" maxLength={2000} rows={3} /></Field>
      <p className="inline-note">快照不会覆盖份额流水；系统会显示快照与已确认流水之间的差异。</p>
    </ActionForm>
  );
}

export function ScheduleForm({ product, done }: { product: Product; done: () => void }) {
  const [frequency, setFrequency] = useState(product.frequency);
  return (
    <ActionForm
      done={done}
      submit={(f) =>
        put(`/products/${product.id}/schedule`, {
          expected: f.get("expected") === "on",
          frequency: val(f, "frequency"),
          weekday: Number(val(f, "weekday")),
          cutoff: val(f, "cutoff"),
        })
      }
    >
      <p className="inline-note">{product.name} · 配置由本牌照管理员维护。</p>
      <label className="check-line">
        <input name="expected" type="checkbox" defaultChecked={product.expected} />
        纳入应收检查
      </label>
      <div className="field-pair">
        <Field label="发送频率">
          <select name="frequency" value={frequency} onChange={e => setFrequency(e.target.value as Product["frequency"])}>
            <option value="daily">日频</option>
            <option value="weekly">周频</option>
            <option value="off">不发送</option>
          </select>
        </Field>
        <Field label="每日接收截止时间">
          <Input key={frequency} name="cutoff" type="time" required readOnly={frequency === "daily"} defaultValue={frequency === "daily" ? "15:00" : product.cutoff} />
        </Field>
      </div>
      <Field label="周频对应估值日">
        <select name="weekday" defaultValue={product.weekday}>
          {["周一", "周二", "周三", "周四", "周五", "周六", "周日"].map((d, i) => (
            <option key={i} value={i}>
              {d}
            </option>
          ))}
        </select>
      </Field>
      <p className="inline-note">交易日历尚未联调，应收检查须选择估值日期；法定假日不自动推算。</p>
    </ActionForm>
  );
}

export function LifecycleForm({ product, done }: { product: Product; done: () => void }) {
  const [status, setStatus] = useState<Product["lifecycle_status"]>(
    product.lifecycle_status === "active"
      ? "liquidating"
      : product.lifecycle_status === "liquidating"
        ? "liquidated"
        : "active",
  );
  return (
    <ActionForm
      done={done}
      label="确认变更产品状态"
      submit={(form) => {
        const file = form.get("material");
        if (file instanceof File && file.size === 0) form.delete("material");
        return api(`/products/${product.id}/lifecycle`, { method: "POST", body: form });
      }}
    >
      <p className="inline-note">
        {product.name} · 当前状态：{lifecycleLabel(product.lifecycle_status)}。状态变化将记录实际操作账号。
      </p>
      <Field label="变更为">
        <select
          name="status"
          value={status}
          onChange={(event) => setStatus(event.target.value as Product["lifecycle_status"])}
        >
          <option value="active">运作中</option>
          <option value="liquidating">清算中</option>
          <option value="liquidated">已清算</option>
          <option value="archived">已归档</option>
        </select>
      </Field>
      <Field label={status === "liquidated" ? "清算完成日期" : "状态生效日期"}>
        <Input name="effective_date" type="date" required={status === "liquidated"} />
      </Field>
      <Field label="变更原因">
        <textarea name="reason" required rows={4} maxLength={2000} />
      </Field>
      <Field
        label="清算或状态依据材料"
        hint={status === "liquidated" ? "已清算必须上传清算报告或托管确认材料" : "其他状态可选"}
      >
        <Input name="material" type="file" required={status === "liquidated"} />
      </Field>
      {status === "active" ? (
        <p className="inline-note">恢复运作后不会自动恢复应收规则，请再到“应收设置”确认发送频率。</p>
      ) : status === "liquidated" || status === "archived" ? (
        <p className="inline-note">
          保存后将停止净值应收并从日常列表隐藏；历史净值、邮件、材料和处理记录均保留。
        </p>
      ) : (
        <p className="inline-note">清算中产品仍显示在日常列表，应收规则可由管理员单独调整。</p>
      )}
    </ActionForm>
  );
}

export const roles: Record<string, string> = {
  admin: "系统管理员",
  operator: "运营人员",
  operations_lead: "运营负责人",
  manager_head: "管理层（本牌照）",
  group_viewer: "集团查看授权",
  fund_manager: "基金经理",
  trader: "交易员",
  compliance: "合规风控",
  finance: "财务",
};
export function MemberForm({
  managerId,
  member,
  products,
  done,
}: {
  managerId: string;
  member?: Member;
  products: Product[];
  done: () => void;
}) {
  return (
    <ActionForm
      done={done}
      label={member ? "更新授权" : "创建账号"}
      submit={(f) => {
        const access = {
          roles: f.getAll("roles"),
          can_download: f.get("download") === "on",
          product_ids: f.getAll("products"),
        };
        return member
          ? put(`/managers/${managerId}/members/${member.user_id}`, access)
          : post(`/managers/${managerId}/members`, {
              ...access,
              name: val(f, "name"),
              email: val(f, "email"),
              password: String(f.get("password")),
            });
      }}
    >
      {member ? (
        <p>
          {member.name} · {member.email}
        </p>
      ) : (
        <>
          <Field label="姓名">
            <Input name="name" required maxLength={80} />
          </Field>
          <Field label="登录邮箱">
            <Input name="email" type="email" required autoComplete="off" />
          </Field>
          <Field label="初始密码（12–128 位）">
            <Input
              name="password"
              type="password"
              minLength={12}
              maxLength={128}
              required
              autoComplete="new-password"
            />
          </Field>
        </>
      )}
      <div className="role-grid">
        {Object.entries(roles).map(([key, label]) => (
          <label key={key} className="check-line">
            <input
              name="roles"
              value={key}
              type="checkbox"
              defaultChecked={member?.roles.includes(key)}
            />
            {label}
          </label>
        ))}
      </div>
      <label className="check-line">
        <input name="download" type="checkbox" defaultChecked={member?.can_download} />
        允许下载本牌照原始资料（独立授权）
      </label>
      <Field label="基金经理／交易员／财务可查看的产品">
        <div className="grant-list">
          {products.length ? (
            products.map((p) => (
              <label key={p.id} className="check-line">
                <input
                  name="products"
                  type="checkbox"
                  value={p.id}
                  defaultChecked={member?.product_ids.includes(p.id)}
                />
                {p.name}
              </label>
            ))
          ) : (
            <small>暂无产品</small>
          )}
        </div>
      </Field>
      <p className="inline-note">
        管理员拥有当前牌照全部页面和操作权限。同集团运营可查看其他牌照，但只能操作自己所属牌照；异常由牌照内全员共享处理。
      </p>
    </ActionForm>
  );
}
