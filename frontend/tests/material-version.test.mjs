import assert from "node:assert/strict";
import test from "node:test";

import {
  materialVerificationLabel,
  materialVerificationState,
} from "../src/material-version.ts";

test("资料版本状态使用稳定中文标签和视觉等级", () => {
  assert.equal(materialVerificationLabel("pending_verification"), "待核验");
  assert.equal(materialVerificationLabel("valid"), "有效");
  assert.equal(materialVerificationLabel("expired"), "已过期");
  assert.equal(materialVerificationLabel("disabled"), "已停用");
  assert.equal(materialVerificationState("valid"), "completed");
  assert.equal(materialVerificationState("pending_verification"), "review");
  assert.equal(materialVerificationState("expired"), "archived");
});
