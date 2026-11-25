import test from "node:test";
import assert from "node:assert/strict";
import { shanghaiToday, openingRuleLabel, openingDateLabel } from "../src/opening-rule.ts";

test("赎回默认日期按上海日期，跨 UTC 日界仍正确", () => {
  assert.equal(shanghaiToday(new Date("2026-10-27T16:01:00Z")), "2026-10-28");
  assert.equal(shanghaiToday(new Date("2026-10-27T15:59:00Z")), "2026-10-27");
});
test("开放规则与顺延日期向用户说明依据", () => {
  assert.equal(openingRuleLabel({}), "暂未设置");
  assert.equal(openingRuleLabel({ mode: "weekly", weekdays: [0, 4] }), "每周一、周五");
  assert.equal(openingRuleLabel({ mode: "quarterly", quarter_month: 3, day: 15 }), "每季度第 3 个月 · 15 日");
  assert.equal(openingRuleLabel({ mode: "monthly", month_end: true }), "每月 月末");
  assert.equal(openingDateLabel({ date: "2026-10-08", nominal_dates: ["2026-10-01"] }), "2026-10-08 · 由 2026-10-01 顺延");
});
