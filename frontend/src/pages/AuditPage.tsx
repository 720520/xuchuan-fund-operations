import { Check, ShieldCheck } from "lucide-react";

import { timestamp, type Audit } from "../api";
import { Empty, ErrorNote, PageTitle } from "../components/workspace-primitives";

type AuditPageProps = {
  records?: Audit[];
  error?: string;
};

export function AuditPage({ records, error }: AuditPageProps) {
  return (
    <>
      <PageTitle
        eyebrow="A RECORD OF EVERY STEP"
        title="业务留痕"
        text="产品建档、数据确认、权限调整与材料下载，按发生顺序记录。"
      />
      <ErrorNote error={error} />
      <section className="panel">
        <div className="panel-head">
          <h2>最近 500 条操作记录</h2>
          <ShieldCheck size={18} />
        </div>
        {records?.length ? (
          <div className="audit-feed">
            {records.map((record) => (
              <article key={record.id}>
                <span className="audit-icon">
                  <Check size={14} />
                </span>
                <div>
                  <strong>{record.actor_name}</strong>
                  <span className="audit-action">{record.action}</span>
                  <small>{timestamp(record.created_at)}</small>
                  <details>
                    <summary>查看依据与对象标识</summary>
                    <p>{record.object_id}</p>
                    <pre>{JSON.stringify(record.details, null, 2)}</pre>
                  </details>
                </div>
              </article>
            ))}
          </div>
        ) : (
          <Empty title="暂无操作记录" text="发生业务操作后，记录会出现在这里。" />
        )}
      </section>
    </>
  );
}
