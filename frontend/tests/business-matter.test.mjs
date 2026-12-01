import assert from "node:assert/strict";
import test from "node:test";

import {
  businessMatterRoleLabel,
  businessMatterStatusLabel,
  businessMatterTerminal,
  businessMatterTypeLabel,
} from "../src/business-matter.ts";

test("业务事项使用稳定的类型、状态和证据文案", () => {
  assert.equal(businessMatterTypeLabel("subscription"), "认购");
  assert.equal(businessMatterTypeLabel("purchase"), "申购");
  assert.equal(businessMatterStatusLabel("payment_pending"), "待付款");
  assert.equal(businessMatterRoleLabel("confirmation"), "确认单");
  assert.equal(businessMatterTerminal("completed"), true);
  assert.equal(businessMatterTerminal("confirmed"), false);
});
