import type { MaterialBulkResult } from "./api";

export function materialBulkSummary(summary: MaterialBulkResult["summary"]) {
  return `成功 ${summary.created} · 重复复用 ${summary.duplicate_reused} · 冲突 ${summary.conflict} · 失败 ${summary.failed}`;
}

export function materialPreflightPrefix(level: "error" | "warning") {
  return level === "error" ? "阻断" : "提示";
}
