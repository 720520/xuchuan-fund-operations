import test from "node:test";
import assert from "node:assert/strict";
import { folderMap, folderPath, moveTargets, visibleEntries } from "../src/features/file-library/tree.ts";

const items = [
  { id: "a", name: "协议", parent_id: null },
  { id: "b", name: "草稿", parent_id: "a" },
  { id: "c", name: "材料", parent_id: null },
  { id: "d", name: "签字版", filename: "ABC.pdf", parent_id: "b", document_id: "1" },
  { id: "e", name: "ABC.xlsx", filename: "ABC.xlsx", parent_id: "c", document_id: "2" },
];
const folders = folderMap(items);

test("search covers display names and originals only under the current folder", () => {
  const find = (parent, term) => visibleEntries(items, folders, parent, term).map(item => item.id);
  assert.deepEqual(find(null, ""), ["a", "c"]);
  assert.deepEqual(find(null, " abc "), ["d", "e"]);
  assert.deepEqual(find("a", "abc"), ["d"]);
  assert.deepEqual(find("a", "签字"), ["d"]);
  assert.deepEqual(find("b", "协议"), []);
});

test("nested locations stay readable and moving cannot target the current subtree", () => {
  assert.deepEqual(folderPath(folders, "b").map(item => item.name), ["协议", "草稿"]);
  assert.deepEqual(moveTargets(items, items[0]), [{ id: "c", name: "材料" }]);
  assert.ok(moveTargets(items, items[4]).some(item => item.name === "协议 / 草稿"));
});

test("adding an archived original offers all nested folders and no files", () => {
  const paths = moveTargets(items);
  assert.deepEqual(paths.map(target => target.id).sort(), ["a", "b", "c"]);
  assert.equal(paths.find(target => target.id === "b").name, "协议 / 草稿");
});
