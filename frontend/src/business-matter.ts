export const businessMatterTypeLabel = (value: string) =>
  ({ subscription: "认购", purchase: "申购", redemption: "赎回" })[value] || value;

export const businessMatterStatusLabel = (value: string) =>
  ({ draft: "草稿", applied: "已申请", accepted: "已受理", confirmed: "已确认", payment_pending: "待付款", completed: "已完成", failed: "失败", withdrawn: "已撤回" })[value] || value;

export const businessMatterTerminal = (value: string) =>
  ["completed", "failed", "withdrawn"].includes(value);

export const businessMatterRoleLabel = (value: string) =>
  ({ application: "申请单", acceptance: "受理材料", confirmation: "确认单", payment: "付款凭证", refund: "退款凭证", other: "其他证据" })[value] || value;
