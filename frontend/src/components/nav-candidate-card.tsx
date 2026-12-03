import { number, sourceLabel, timestamp, type Nav, type NavEvidence } from "../api";
import { updateTitleHint } from "../nav-evidence";
import { Button } from "./ui/button";

export function NavCandidateCard({ candidate: r, selected, disabled, canArchive, canDownload, canReadInvestors, onSelect, onPreview, onOpenMail }: {
  candidate: Nav; selected: boolean; disabled: boolean; canArchive: boolean; canDownload: boolean;
  canReadInvestors: boolean; onSelect: () => void; onPreview: (id: string) => void; onOpenMail: (id: string) => void;
}) {
  const missing = [["累计净值", r.accumulated_nav], ["规模", r.net_assets], ["总份额", r.total_shares]]
    .filter(([, value]) => value == null).map(([label]) => label);
  const renderSource = (source: NavEvidence) => <div className="nav-candidate-source" key={`${source.document_id}:${source.row_key}`}>
        {updateTitleHint(source) && <span className="nav-update-hint">{updateTitleHint(source)}</span>}
        <p>邮件：{source.mail_title || "未关联来源邮件"}</p>
        <small>{source.sender || "归档材料"} · 收到 {timestamp(source.received_at)}</small>
        <p>附件：{source.filename}</p>
        {source.row_key && <small>原表位置：{source.row_key}</small>}
        <div className="row-actions">
          {canArchive && source.mail_item_id && (source.mail_category !== "investor_redemption" || canReadInvestors) && <Button variant="outline" onClick={() => onOpenMail(source.mail_item_id!)}>查看此来源邮件</Button>}
          {canArchive && canDownload && <>
            <Button variant="outline" onClick={() => onPreview(source.document_id)}>预览此附件</Button>
            <a className="text-link" href={`/api/documents/${source.document_id}/download`}>下载附件</a>
          </>}
        </div>
      </div>;
  return <div className={`candidate-card nav-candidate-card${selected ? " selected" : ""}`}>
    <label className="nav-candidate-choice">
      <input name="candidate" type="radio" value={r.id} checked={selected} onChange={onSelect} disabled={disabled} />
      <div>
        <strong>{r.share_name || "份额类别待核对"} · 估值日 {r.valuation_date}</strong>
        <div><span className="candidate-nav">{number(r.unit_nav, 6)}</span><small>累计净值 {number(r.accumulated_nav, 6)}</small></div>
        <small>{sourceLabel(r.source)} · 收到 {timestamp(r.received_at)}</small>
        <small>规模 {number(r.net_assets, 2)} 元 / 总份额 {number(r.total_shares, 4)} 份</small>
        <small>{missing.length ? `未提供：${missing.join("、")}` : "净值、规模与份额字段齐全"}</small>
      </div>
    </label>
    {r.validation.map(v => <p className="parse-error" key={v.rule}>{v.message}{!v.overridable ? "（不可豁免）" : ""}</p>)}
    <div className="nav-candidate-evidence">
      {!r.evidence?.length && <small>暂无关联附件依据，请结合录入记录核对。</small>}
      {r.evidence?.[0] && renderSource(r.evidence[0])}
      {(r.evidence?.length || 0) > 1 && <details className="nav-other-sources">
        <summary>其他 {r.evidence!.length - 1} 份来源{r.evidence!.slice(1).some(source => updateTitleHint(source)) ? "（含更新标注）" : ""}</summary>
        {r.evidence!.slice(1).map(renderSource)}
      </details>}
    </div>
  </div>;
}
