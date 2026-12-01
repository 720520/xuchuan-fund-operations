import type { BusinessMatter, MailAttachmentRoute } from "./api";

export const mailRouteCategoryLabels: Record<MailAttachmentRoute["category"], string> = {
  subscription_redemption_confirmation: "申赎确认",
  account_opening_feedback: "开户反馈",
  contract: "合同",
  nav: "净值",
  ordinary_notice: "普通通知",
  pending: "待整理",
};

export const mailRouteStatusLabels: Record<MailAttachmentRoute["status"], string> = {
  pending: "待整理",
  suggested: "有候选",
  confirmed: "已确认",
  dismissed: "已整理（无需关联）",
};

export const mailRouteDecisionLabels: Record<string, string> = {
  confirmed: "确认关联", corrected: "更正关联", unlinked: "解除关联",
  classification_corrected: "修正分类", dismissed: "无需关联，标记已整理", reopened: "恢复待整理",
};

export function buildMailRouteConfirmItems(
  routes: MailAttachmentRoute[],
  selectedRouteIds: Set<string>,
  matterByRoute: Record<string, string>,
  matters: Pick<BusinessMatter, "id" | "revision">[],
) {
  const matterMap = new Map(matters.map((matter) => [matter.id, matter]));
  return routes
    .filter((route) => selectedRouteIds.has(route.id))
    .map((route) => {
      const matterId = matterByRoute[route.id] ?? route.candidates[0]?.business_matter_id;
      const candidate = route.candidates.find(value => value.business_matter_id === matterId);
      const matter = matterMap.get(matterId) || (candidate?.matter_revision ? {
        id: candidate.business_matter_id, revision: candidate.matter_revision,
      } : undefined);
      if (!matter) throw new Error(`附件“${route.filename}”尚未选择业务事项`);
      return {
        route_id: route.id,
        route_revision: route.revision,
        business_matter_id: matter.id,
        matter_revision: matter.revision,
      };
    });
}
