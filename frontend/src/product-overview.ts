import type { Product } from "./api";

// Only an explicitly identified aggregate share is a product total. Never
// substitute A/B classes, add the total twice, or average their NAVs.
export function productTotal(product: Pick<Product, "shares">) {
  const totals = product.shares.filter((share) =>
    ["总", "总份额", "合计", "总计", "total"].includes(share.name.trim().toLowerCase()),
  );
  return totals.length === 1 ? totals[0] : null;
}

export function productTotalShares(product: Pick<Product, "shares">) {
  const latest = productTotal(product)?.latest;
  const basis = latest?.total_shares_basis;
  return basis?.valuation_date === latest?.valuation_date && basis
    ? basis.value : latest?.total_shares ?? null;
}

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
