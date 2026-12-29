import { test } from "node:test";
import assert from "node:assert/strict";
import { rangeStart } from "../src/features/weekly-reports/report-range.ts";

test("报表区间跟随截止日并处理月末、跨年和闰年", () => {
  assert.equal(rangeStart("近一周", "2026-01-02", ""), "2025-12-26");
  assert.equal(rangeStart("近一月", "2024-03-31", ""), "2024-02-29");
  assert.equal(rangeStart("近三月", "2026-05-31", ""), "2026-02-28");
  assert.equal(rangeStart("今年以来", "2026-12-31", ""), "2026-01-01");
  assert.equal(rangeStart("近一周", "", ""), "");
});

test("清空区间沿用份额起算日，自定义起点不随截止日改变", () => {
  assert.equal(rangeStart("成立以来", "2026-12-31", "2024-10-18"), "");
  assert.equal(rangeStart("自定义", "2026-10-01", "2024-10-18"), "2024-10-18");
  assert.equal(rangeStart("自定义", "", "2024-10-18"), "2024-10-18");
});
