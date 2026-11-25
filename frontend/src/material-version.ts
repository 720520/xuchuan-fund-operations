export type MaterialVerificationStatus =
  | "pending_verification"
  | "valid"
  | "expired"
  | "disabled";

export function materialVerificationLabel(status?: string) {
  return {
    pending_verification: "待核验",
    valid: "有效",
    expired: "已过期",
    disabled: "已停用",
  }[status || ""] || "待核验";
}

export function materialVerificationState(status?: string) {
  if (status === "valid") return "completed";
  if (status === "pending_verification" || !status) return "review";
  return "archived";
}
