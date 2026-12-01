import assert from "node:assert/strict";
import test from "node:test";

import { groupOpeningItems, openingPackageBlockers } from "../src/account-opening-state.ts";

const item = (id, quality_status, required, decision_status, selected_version_id = null) => ({
  id, quality_status, required, decision_status, selected_version_id,
});

test("开户清单按可用、待确认、缺失和过期稳定分组", () => {
  assert.deepEqual(groupOpeningItems([
    item("a", "ready", true, "accepted", "v1"),
    item("b", "needs_confirmation", true, "suggested"),
    item("c", "expired", false, "expired"),
    item("d", "missing", true, "missing"),
  ]), {
    ready: ["a"], needs_confirmation: ["b"], missing: ["d"], expired: ["c"],
  });
});

test("只有未冻结的必需项阻断资料包，补件可限定请求项", () => {
  const items = [
    item("accepted", "ready", true, "accepted", "v1"),
    item("required", "missing", true, "missing"),
    item("optional", "missing", false, "missing"),
  ];
  assert.deepEqual(openingPackageBlockers(items).map((value) => value.id), ["required"]);
  assert.deepEqual(openingPackageBlockers(items, ["accepted"]).map((value) => value.id), []);
});
