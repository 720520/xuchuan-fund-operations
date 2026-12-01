import type { ProductCandidateGroup } from "./api";

export type MailIntake = {
  manager_id: string; snapshot: string; updated_at: string;
  mail_count: number; document_count: number; discovered_products: number; new_products: number;
  known_products: { id: string; code: string; name: string; lifecycle_status: string }[];
  candidates: ProductCandidateGroup[];
  stages: { key: string; label: string; pending: number; succeeded: number; review: number }[];
  discovering: number; pending: number;
  facts: { nav: number; effective_nav: number; valuations: number; positions: number };
  followup: { products: number; parse_reviews: number; unclassified_mail: number; exceptions: number; mailbox_errors: number };
  has_followup: boolean; can_complete: boolean;
  mailboxes: { label: string; enabled: boolean; since: string; all_folders: boolean; last_sync: string | null; error: string | null }[];
  completion: { at: string; notes: string; has_followup: boolean; current: boolean } | null;
};

export function intakeStatus(data: Pick<MailIntake, "mail_count" | "pending" | "candidates" | "completion">) {
  if (!data.mail_count) return "等待收件";
  if (data.completion?.current) return data.completion.has_followup ? "本轮已整理，保留待跟进" : "本轮整理已确认";
  if (data.candidates.length) return "请确认发现的产品";
  if (data.pending) return "正在整理材料";
  return "待核对整理结果";
}

export function canConfirmIntake(data: MailIntake, acceptedSnapshot: string, loading: boolean, error?: string) {
  return !loading && !error && data.can_complete && !data.completion?.current
    && (!data.has_followup || acceptedSnapshot === data.snapshot);
}
