import assert from "node:assert/strict";
import test from "node:test";

import {
  buildMailRouteConfirmItems,
  mailRouteCategoryLabels,
  mailRouteStatusLabels,
} from "../src/mail-routing.ts";

test("附件分流批量确认固定附件与事项双方 revision", () => {
  const matters = [{ id: "matter-1", revision: 7 }];
  const routes = [{
    id: "route-1",
    filename: "赎回确认.pdf",
    revision: 3,
    candidates: [{ business_matter_id: "matter-1" }],
  }];
  assert.deepEqual(
    buildMailRouteConfirmItems(routes, new Set(["route-1"]), {}, matters),
    [{
      route_id: "route-1",
      route_revision: 3,
      business_matter_id: "matter-1",
      matter_revision: 7,
    }],
  );
});

test("附件分流展示稳定的分类与状态文案", () => {
  assert.equal(mailRouteCategoryLabels.subscription_redemption_confirmation, "申赎确认");
  assert.equal(mailRouteCategoryLabels.account_opening_feedback, "开户反馈");
  assert.equal(mailRouteCategoryLabels.nav, "净值");
  assert.equal(mailRouteStatusLabels.pending, "待整理");
  assert.equal(mailRouteStatusLabels.confirmed, "已确认");
});

test("第201个附件的候选不依赖最近100笔业务预加载，使用候选携带的revision", () => {
  const route = { id: "route-201", filename: "历史确认单.pdf", revision: 4,
    candidates: [{ business_matter_id: "matter-120", matter_revision: 8 }] };
  assert.deepEqual(buildMailRouteConfirmItems([route], new Set([route.id]), {}, []), [{
    route_id: route.id, route_revision: 4, business_matter_id: "matter-120", matter_revision: 8,
  }]);
});

test("远程改选业务缓存不被当前候选替换，只有当前页勾选附件进入批量提交", () => {
  const route = { id: "route-201", filename: "确认单.pdf", revision: 3,
    candidates: [{ business_matter_id: "suggested", matter_revision: 5 }] };
  assert.deepEqual(buildMailRouteConfirmItems([route], new Set(["route-1", route.id]),
    { [route.id]: "searched-matter" }, [{ id: "searched-matter", revision: 12 }]), [{
    route_id: route.id, route_revision: 3, business_matter_id: "searched-matter", matter_revision: 12,
  }]);
  assert.throws(() => buildMailRouteConfirmItems([route], new Set([route.id]), { [route.id]: "missing" }, []), /尚未选择业务事项/);
});
