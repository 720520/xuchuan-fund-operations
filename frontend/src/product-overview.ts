import type { Product } from "./api";

// Only an explicitly identified aggregate share is a product total. Never
// substitute A/B classes, add the total twice, or average their NAVs.
export function productTotal(product: Pick<Product, "shares">) {
  const totals = product.shares.filter((share) =>
    ["总", "总份额", "合计", "总计", "total"].includes(share.name.trim().toLowerCase()),
  );
  return totals.length === 1 ? totals[0] : null;
}

export const openingLabel = (kind: Product["opening_kind"]) =>
  kind === "both" ? "申购 / 赎回开放" : kind === "subscription" ? "申购开放" : kind === "redemption" ? "赎回开放" : "待配置";

export function platformUrl(value: string | null | undefined) {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password ? url.href : null;
  } catch { return null; }
}

export function shanghaiDay() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
}

export function upcomingProducts(products: Product[], day: string, days = 7) {
  const until = new Date(`${day}T00:00:00Z`);
  until.setUTCDate(until.getUTCDate() + days);
  const end = until.toISOString().slice(0, 10);
  return products.filter(p => p.next_open_date && p.next_open_date >= day && p.next_open_date < end)
    .sort((a, b) => a.next_open_date!.localeCompare(b.next_open_date!) || a.name.localeCompare(b.name));
}
