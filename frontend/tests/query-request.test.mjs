import assert from "node:assert/strict";
import test from "node:test";
import { startQueryRequest } from "../src/query-request.ts";

const deferred = () => {
  let resolve, reject;
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
};
const tick = () => new Promise(resolve => setImmediate(resolve));

test("较慢的旧搜索即使忽略取消，也不会覆盖较新的查询结果", async () => {
  const old = deferred(), latest = deferred(), results = [];
  let oldSignal;
  const cancel = startQueryRequest(signal => { oldSignal = signal; return old.promise; }, value => results.push(value), error => results.push(error));
  cancel();
  startQueryRequest(() => latest.promise, value => results.push(value), error => results.push(error));
  latest.resolve({ items: ["第101笔业务"], total: 1 });
  await tick();
  old.resolve({ items: ["旧关键词结果"], total: 120 });
  await tick();
  assert.equal(oldSignal.aborted, true);
  assert.deepEqual(results, [{ items: ["第101笔业务"], total: 1 }]);
});

test("离开查询后的迟到错误不覆盖新页面，当前请求错误仍可展示", async () => {
  const old = deferred(), current = deferred(), errors = [];
  const cancel = startQueryRequest(() => old.promise, () => {}, error => errors.push(error.message));
  cancel();
  startQueryRequest(() => current.promise, () => {}, error => errors.push(error.message));
  old.reject(new Error("旧页已取消"));
  current.reject(new Error("当前查询失败"));
  await tick();
  assert.deepEqual(errors, ["当前查询失败"]);
});
