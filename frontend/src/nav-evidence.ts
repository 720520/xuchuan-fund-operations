import type { Nav, NavEvidence } from "./api";

// Quote an explicit title marker, never infer replacement from delivery time.
export function updateTitleHint(source: NavEvidence): string | null {
  const marker = /(?:^|[【（(，,：:\s])(有更新|估值有更新|以此为准|更正|更正版|修订版|更新版|更正通知)(?=$|[】）)，,：:\s])/u;
  for (const [label, title] of [["邮件标题", source.mail_title], ["附件名称", source.filename]]) {
    const match = title?.match(marker);
    if (match) return `${label}标注“${match[1]}”`;
  }
  return null;
}

export function candidateDocument(candidate?: Nav): string | undefined {
  if (!candidate) return undefined;
  return candidate.evidence?.find(source => source.document_id === candidate.document_id)?.document_id
    || candidate.evidence?.[0]?.document_id || candidate.document_id || undefined;
}
