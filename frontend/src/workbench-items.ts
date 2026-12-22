import type { OperationWorkItem, OperationsWorkbench, Task } from "./api";

export type WorkbenchFilter = "all" | "today" | "next_7_days" | "waiting_external";
export type WorkbenchTag = "overdue" | "missing_materials" | "pending_mail" | "batchable";
export type WorkbenchEntry = {
  key: string;
  item?: OperationWorkItem;
  task?: Task;
  date: string;
  groups: Set<string>;
};

// Group cards may contain the same source record. Merge memberships, never
// collapse different attachments or business records merely sharing a target.
export function workbenchEntries(data: OperationsWorkbench | undefined, tasks: Task[], today: string): WorkbenchEntry[] {
  const entries = new Map<string, WorkbenchEntry>();
  for (const [group, items] of Object.entries(data?.groups || {})) {
    for (const item of items) {
      if (item.source === "batch" || ["completed", "cancelled"].includes(item.status || "")) continue;
      const key = `${item.source || item.target_type}:${item.id}`;
      const entry = entries.get(key) || { key, item, date: item.business_date || "", groups: new Set<string>() };
      entry.groups.add(group);
      if (item.source === "mail" && (data?.counts.batchable || 0) > 0) entry.groups.add("batchable");
      entries.set(key, entry);
    }
  }
  for (const task of tasks) {
    if (task.status === "resolved") continue;
    const date = task.payload.due_date || "";
    const groups = new Set<string>();
    if (date && date < today) groups.add("overdue");
    if (date === today) groups.add("today");
    if (task.kind === "missing") groups.add("missing_materials");
    if (task.mail_item_id) groups.add("pending_mail");
    const key = `task:${task.id}`;
    entries.set(key, { key, task, date, groups });
  }
  return [...entries.values()].sort((a, b) =>
    Number(b.groups.has("overdue")) - Number(a.groups.has("overdue")) ||
    Number(a.groups.has("waiting_external")) - Number(b.groups.has("waiting_external")) ||
    (a.date || "9999").localeCompare(b.date || "9999") ||
    (a.item?.due_at || "9999").localeCompare(b.item?.due_at || "9999") || a.key.localeCompare(b.key),
  );
}

export function filterWorkbench(entries: WorkbenchEntry[], filter: WorkbenchFilter, tag: WorkbenchTag | "", today: string) {
  const end = new Date(`${today}T00:00:00Z`);
  end.setUTCDate(end.getUTCDate() + 7);
  const endDate = end.toISOString().slice(0, 10);
  return entries.filter(entry => {
    if (tag && !entry.groups.has(tag)) return false;
    if (filter === "all") return true;
    if (filter === "waiting_external") return entry.groups.has(filter);
    if (entry.groups.has("waiting_external")) return false;
    if (filter === "today") return entry.date === today;
    return Boolean(entry.date && entry.date > today && entry.date <= endDate);
  });
}
