import type { AccountOpeningBatchItem } from "./api";

export function openingPackageBlockers(
  items: AccountOpeningBatchItem[],
  requestedItemIds?: string[],
) {
  const requested = requestedItemIds ? new Set(requestedItemIds) : null;
  return items.filter((item) =>
    (!requested || requested.has(item.id))
    && item.required
    && (!item.selected_version_id || !["accepted", "replaced"].includes(item.decision_status)),
  );
}

export function groupOpeningItems(items: AccountOpeningBatchItem[]) {
  return items.reduce<Record<AccountOpeningBatchItem["quality_status"], string[]>>(
    (groups, item) => {
      groups[item.quality_status].push(item.id);
      return groups;
    },
    { ready: [], needs_confirmation: [], missing: [], expired: [] },
  );
}
