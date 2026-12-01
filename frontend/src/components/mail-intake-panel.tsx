import { useState } from "react";
import { post, timestamp } from "../api";
import { ActionForm, Field, val } from "../forms";
import { canConfirmIntake, intakeStatus, type MailIntake } from "../mail-intake";
import { useQueryResource } from "../query-resource";
import { ProductCandidateList } from "./mail-product-candidates";
import { Button } from "./ui/button";
import { ErrorNote } from "./workspace-primitives";
import "../mail-intake.css";

export function MailIntakePanel({ managerId, revision, canWrite, onChanged, onOpenProduct, onOpenResults, onOpenExceptions }: {
  managerId: string; revision: number; canWrite: boolean; onChanged: () => void;
  onOpenProduct: (id: string) => void; onOpenResults: () => void; onOpenExceptions: () => void;
}) {
  const [refresh, setRefresh] = useState(0);
  const [acceptedSnapshot, setAcceptedSnapshot] = useState("");
  const state = useQueryResource<MailIntake>(`/managers/${managerId}/mail-intake`, revision + refresh);
  const data = state.data;
  const saved = () => { setAcceptedSnapshot(""); setRefresh(n => n + 1); onChanged(); };
  return <section className="panel mail-intake" aria-label="邮件整理流程">
    <div className="panel-head"><div><h2>邮件整理</h2><p>发现产品 → 确认档案 → 自动解析 → 核对整理结果</p></div>
      <Button variant="outline" disabled={state.loading} onClick={() => setRefresh(n => n + 1)}>刷新整理进度</Button>
    </div>
    <ErrorNote error={state.error} />
    {!data && <p role="status">{state.loading ? "正在读取已归档邮件…" : "暂时无法读取整理结果，请刷新重试。"}</p>}
    {data && <>
      <div className="intake-heading"><strong role="status">{intakeStatus(data)}</strong><small>上次读取 {timestamp(data.updated_at)} · 按需刷新</small></div>
      <ol className="intake-steps" aria-label="整理步骤">
        <li><span>1 · 扫描邮件</span><strong>{data.mail_count.toLocaleString()} 封已归档</strong><small>{data.document_count.toLocaleString()} 份原件（含邮件和附件）</small></li>
        <li><span>2 · 确认产品</span><strong>发现 {data.discovered_products} 只产品</strong><small>{data.known_products.length} 只已关联 · {data.candidates.length} 项待核对（含新产品 {data.new_products} 只）</small></li>
        <li><span>3 · 自动解析</span><strong>{data.pending ? `${data.pending} 项等待处理` : "当前处理队列已结束"}</strong><small>建档后自动接续净值、估值及投资者份额表</small></li>
        <li><span>4 · 核对结果</span><strong>{data.completion?.current ? "本轮已确认" : "等待人工确认"}</strong><small>待跟进事项继续保留</small></li>
      </ol>
      <p className="inline-note">范围为当前已归档邮件及附件；产品数量只代表其中已识别的产品。邮箱历史邮件分批同步，新邮件或处理结果变化后需再次核对。</p>
      <details className="intake-detail"><summary>接收范围与已关联产品</summary>
        {data.mailboxes.length ? <ul>{data.mailboxes.map(box => <li key={box.label}>{box.label}：{box.enabled ? "同步已启用" : "同步已停用"} · 自 {box.since} · {box.all_folders ? "全部业务文件夹" : "指定文件夹"}
          <small className="block-sub">{box.error || (box.last_sync ? `最近同步 ${timestamp(box.last_sync)}` : "尚无成功同步记录")}</small></li>)}</ul> : <p>尚未接入邮箱，可在“组织与权限”中添加并启用。</p>}
        <div className="intake-products">{data.known_products.map(product => <Button key={product.id} variant="ghost" onClick={() => onOpenProduct(product.id)}>{product.code} · {product.name}</Button>)}</div>
      </details>
      {data.candidates.length > 0 && <details className="intake-detail" open><summary>确认产品档案（{data.candidates.length} 项）</summary>
        <p className="muted">同一产品的历史材料集中展示。确认一个产品后即可接续解析，其他产品可以稍后处理。</p>
        <ProductCandidateList managerId={managerId} groups={data.candidates} revision={revision + refresh}
          canWrite={canWrite} onChanged={saved} onOpenProduct={onOpenProduct} />
      </details>}
      <details className="intake-detail"><summary>查看解析结果与待跟进事项</summary>
        <div className="intake-stage-table"><table><thead><tr><th>材料处理</th><th>已成功</th><th>待处理</th><th>需核对结果</th></tr></thead><tbody>
          {data.stages.map(stage => <tr key={stage.key}><th>{stage.label}</th><td>{stage.succeeded}</td><td>{stage.pending}</td><td>{stage.review}</td></tr>)}
        </tbody></table></div>
        {data.discovering > 0 && <p>还有 {data.discovering} 项材料等待后台识别或建立处理任务。</p>}
        <p>已生成 {data.facts.effective_nav.toLocaleString()} 条有效净值、{data.facts.valuations.toLocaleString()} 份估值快照、{data.facts.positions.toLocaleString()} 条投资者持仓快照。</p>
        <p>待核对产品 {data.followup.products} 项 · 待分类邮件 {data.followup.unclassified_mail} 封 · 相关未解决异常 {data.followup.exceptions} 项 · 邮箱故障 {data.followup.mailbox_errors} 项。</p>
        <small className="muted">需核对结果保留原处理状态，相关异常可能已人工处理；各类数量可能重叠，不相加作为业务待办总数。</small>
        <div className="row-actions"><Button variant="outline" onClick={onOpenResults}>查看净值与估值</Button><Button variant="outline" onClick={onOpenExceptions}>查看与处理异常</Button></div>
      </details>
      {data.completion && <p className="inline-note">上次整理确认：{timestamp(data.completion.at)}{data.completion.has_followup ? "，保留待跟进事项" : ""}。
        {!data.completion.current && "材料或结果已有变化，请核对后重新确认。"}{data.completion.notes && ` 备注：${data.completion.notes}`}</p>}
      {canWrite && !data.completion?.current && <ActionForm label={data.has_followup ? "确认本轮整理，保留待跟进" : "确认本轮整理完成"}
        disabled={!canConfirmIntake(data, acceptedSnapshot, state.loading, state.error)} done={saved} submit={async form => {
          await post(`/managers/${managerId}/mail-intake/complete`, { snapshot: data.snapshot,
            accept_pending: acceptedSnapshot === data.snapshot, notes: val(form, "notes") });
        }}>
        <p className="muted">确认的是当前材料的整理结果；申赎确认、到账和业务办结仍需分别核对。</p>
        {!data.can_complete && <p role="status">{data.mail_count ? "仍有材料等待识别或解析，处理结束后可确认。" : "收到并归档邮件后可开始整理。"}</p>}
        {data.has_followup && <label className="check-line"><input type="checkbox" checked={acceptedSnapshot === data.snapshot}
          onChange={event => setAcceptedSnapshot(event.target.checked ? data.snapshot : "")} />已核对待跟进事项，保留这些事项并完成本轮整理</label>}
        <Field label="整理备注（选填）"><textarea name="notes" maxLength={2000} rows={2} placeholder="记录本轮整理范围或后续安排" /></Field>
      </ActionForm>}
    </>}
  </section>;
}
