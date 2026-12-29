import { test } from "node:test";
import assert from "node:assert/strict";
import { reviewQueue } from "../src/features/weekly-reports/reader-model.ts";

const pending = { review_status: "pending_review" };
const items = [
  { share_id: "A", metrics: { unit_nav: pending, since: { review_status: "verified" }, mtd: pending } },
  { share_id: "B", metrics: { unit_nav: { review_status: "missing_data" }, since: pending } },
];
const cells = items.flatMap(({ share_id: share }) => ["unit_nav", "since"].map(key => ({ share, key })));

test("下一待核按版式跨份额，跳过未展示、已核对和缺数的指标", () => {
  assert.deepEqual(reviewQueue(items, cells, cells[0]), { count: 2, next: cells[3] });
  assert.deepEqual(reviewQueue(items, cells, cells[1]), { count: 2, next: cells[3] });
  assert.deepEqual(reviewQueue(items, cells, cells[3]), { count: 2, next: cells[0] });
});

test("单品或刷新切换中，当前项不重复跳转，额外指标可以回到报表首项", () => {
  assert.deepEqual(reviewQueue(items.slice(0, 1), cells, cells[0]), { count: 1, next: undefined });
  assert.deepEqual(reviewQueue(items, [], cells[0]), { count: 0, next: undefined });
  assert.equal(reviewQueue(items, cells, { share: "A", key: "mtd" }).next, cells[0]);
});
