import assert from "node:assert/strict";
import test from "node:test";

import { materialBulkSummary, materialPreflightPrefix } from "../src/material-bulk.ts";

test("批量结果和预检等级使用稳定、可核对的文案", () => {
  assert.equal(
    materialBulkSummary({ created: 2, duplicate_reused: 1, conflict: 1, failed: 1 }),
    "成功 2 · 重复复用 1 · 冲突 1 · 失败 1",
  );
  assert.equal(materialPreflightPrefix("error"), "阻断");
  assert.equal(materialPreflightPrefix("warning"), "提示");
});
