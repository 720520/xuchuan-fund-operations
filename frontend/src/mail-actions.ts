export const mailCategories: Record<string, string> = {
  nav_valuation: "净值 / 估值", virtual_nav: "虚拟净值 / 业绩报酬估算", futures_settlement: "期货结算", reconciliation_data: "对账 / 数据包",
  risk_monitoring: "风险 / 投监", open_day_calendar: "开放日 / 日历", contract_seal: "合同 / 用印",
  investor_redemption: "申赎 / 投资者", security: "安全提醒", action_required: "业务待办",
  completion_receipt: "完成通知", marketing: "营销信息", other: "其他",
};

// A category correction retains an active follow-up. Archiving is a separate action
// so it never asks the classification endpoint to cancel NAV parsing.
export function mailClassificationPayload(item: { revision: number; status: string; handling_mode: string; action?: { suggested_action: string } | null }, category: string) {
  return {
    revision: item.revision, category,
    handling_mode: item.status !== "completed" && item.handling_mode === "task" ? "task" : "receipt",
    suggested_action: item.status !== "completed" && item.handling_mode === "task" ? item.action?.suggested_action || null : null,
  };
}
