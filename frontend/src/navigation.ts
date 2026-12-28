type Permissions = Partial<Record<"read" | "admin" | "archive" | "member" | "investor_read", boolean>>;

export const workspaceSections = [
  { id: "work", label: "工作台", views: [{ id: "overview", label: "牌照总览" }, { id: "workbench", label: "运营待办" }, { id: "calendar", label: "运营日历" }, { id: "exceptions", label: "异常处理记录" }] },
  { id: "products", label: "产品", views: [{ id: "products", label: "全部产品" }, { id: "nav", label: "净值与估值" }, { id: "weekly-reports", label: "报表中心" }] },
  { id: "mail", label: "邮件", views: [{ id: "mail", label: "邮件中心" }] },
  { id: "business", label: "业务", views: [{ id: "business", label: "申赎业务" }, { id: "opening", label: "开户资料包" }] },
  { id: "archive", label: "档案", views: [{ id: "library", label: "资料夹" }, { id: "upload", label: "文件档案" }] },
  { id: "settings", label: "设置", views: [{ id: "settings", label: "组织与权限" }, { id: "system-update", label: "系统更新" }, { id: "audit", label: "业务留痕" }] },
];

export function canOpenView(view: string, permissions: Permissions = {}) {
  if (["mail", "library", "upload", "opening"].includes(view)) return Boolean(permissions.archive);
  if (view === "business") return Boolean(permissions.investor_read);
  if (view === "exceptions") return Boolean(permissions.member);
  if (view === "settings" || view === "system-update") return Boolean(permissions.admin);
  if (view === "audit") return Boolean(permissions.archive || permissions.admin);
  if (view === "products") return Boolean(permissions.read || permissions.admin);
  return Boolean(permissions.read);
}

export function availableSections(permissions: Permissions = {}) {
  return workspaceSections.map(section => ({
    ...section, views: section.views.filter(view => canOpenView(view.id, permissions)),
  })).filter(section => section.views.length > 0);
}

export function sectionForView(view: string) {
  return workspaceSections.find(section => section.views.some(item => item.id === (view === "product-detail" ? "products" : view)));
}
