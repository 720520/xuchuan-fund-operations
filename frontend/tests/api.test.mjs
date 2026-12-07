import assert from "node:assert/strict";
import test from "node:test";
import { api, ApiError, downloadFile, post } from "../src/api-client.ts";

test("非 JSON 错误保留 HTTP 状态并给出可理解的原因", async t => {
  for (const [status, message] of [[500, "服务器内部错误"], [502, "网关"], [503, "服务暂时不可用"], [504, "服务器处理超时"]]) {
    await t.test(String(status), async t => {
      t.mock.method(globalThis, "fetch", async () => new Response("<html>upstream error</html>", { status }));
      await assert.rejects(post("/documents/example/confirm-product", {}), error => {
        assert.ok(error instanceof ApiError);
        assert.equal(error.status, status);
        assert.ok(error.message.includes(message));
        assert.ok(error.message.includes(`HTTP ${status}`));
        assert.ok(!error.message.includes("<html>"));
        return true;
      });
    });
  }
});

test("成功状态但返回 HTML 或空正文时不能误报建档成功", async t => {
  for (const body of ["<html>login page</html>", ""]) {
    t.mock.method(globalThis, "fetch", async () => new Response(body, { status: 201 }));
    await assert.rejects(post("/documents/example/confirm-product", {}), error =>
      error instanceof ApiError && error.status === 201 && error.message.includes("核对操作结果"));
  }
});

test("正常 JSON 和明确无正文的成功响应仍然可用", async t => {
  t.mock.method(globalThis, "fetch", async () => Response.json({ id: "product-id" }, { status: 201 }));
  assert.deepEqual(await post("/products", {}), { id: "product-id" });
  for (const status of [204, 205]) {
    t.mock.method(globalThis, "fetch", async () => new Response(null, { status }));
    assert.equal(await api("/products/example", { method: "DELETE" }), undefined);
  }
});

test("保留业务错误和字段校验信息，兼容异常 JSON 错误正文", async t => {
  for (const [body, status, expected] of [
    [{ detail: "此产品代码已建档" }, 409, "此产品代码已建档"],
    [{ detail: [{ loc: ["body", "shares", 0], msg: "份额不能为空" }] }, 422, "shares.0: 份额不能为空"],
    [null, 500, "服务器内部错误"],
    [{ detail: { unexpected: true } }, 500, "服务器内部错误"],
    [{ detail: [null, {}] }, 500, "服务器内部错误"],
  ]) {
    t.mock.method(globalThis, "fetch", async () => Response.json(body, { status }));
    await assert.rejects(api("/products"), error => error instanceof ApiError && error.message.includes(expected));
  }
});

test("非 JSON 的 401 仍通知登录过期，登录接口不重复通知", async t => {
  const events = [];
  const previousWindow = globalThis.window;
  globalThis.window = { dispatchEvent: event => events.push(event.type) };
  t.after(() => {
    if (previousWindow === undefined) delete globalThis.window;
    else globalThis.window = previousWindow;
  });
  t.mock.method(globalThis, "fetch", async () => new Response("Unauthorized", { status: 401 }));
  await assert.rejects(api("/products"), /登录已过期/);
  await assert.rejects(api("/auth/login"), /登录已过期/);
  await assert.rejects(downloadFile("/documents/example/download", "example.pdf"), /登录已过期/);
  assert.deepEqual(events, ["session-expired", "session-expired"]);
});

test("下载接口的 HTML 错误使用同样的可读提示", async t => {
  t.mock.method(globalThis, "fetch", async () => new Response("<html>Gateway Timeout</html>", { status: 504 }));
  await assert.rejects(downloadFile("/documents/example/download", "example.pdf"), error =>
    error instanceof ApiError && error.status === 504 && error.message.includes("处理超时"));
});
