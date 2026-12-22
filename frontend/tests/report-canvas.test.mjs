import test from 'node:test';
import assert from 'node:assert/strict';
import { makeNode } from '../src/features/weekly-reports/canvas-model.ts';

test('canvas creates distinct elements without secure-context randomUUID', t => {
  t.after(() => { delete crypto.randomUUID; });
  Object.defineProperty(crypto, 'randomUUID', { value: undefined, configurable: true });
  const nodes = [makeNode('text'), makeNode('shape'), makeNode('shape', { width: 150, height: 150, radius: 640 })];
  assert.equal(new Set(nodes.map(n => n.id)).size, 3);
  for (const node of nodes) assert.match(node.id, /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/);
});

import { canvasContentHeight, coveredCells, fitNode, pageCopy } from '../src/features/weekly-reports/canvas-model.ts';

test('merged table cells survive a split and work with bound values', () => {
  const first = makeNode('table');
  const second = makeNode('table');
  first.table.cells[0][1].rowspan = 2;
  assert.deepEqual([...coveredCells(first.table)], ['1-1']);
  assert.equal(coveredCells(second.table).size, 0);
  first.table.cells[0][1].rowspan = 1;
  assert.equal(coveredCells(first.table).size, 0);
  assert.equal(first.table.cells[1][1].binding, 'unit_nav');
});

test('multi-page copy keeps relative positions and reserves the source footer', () => {
  const original = {width: 1280, height: 1810, nodes: [makeNode('table')]};
  const copy = pageCopy(original, 0);
  assert.equal(copy.height, 3620);
  assert.equal(copy.nodes[1].y, original.nodes[0].y + 1810);
  assert.notEqual(copy.nodes[0].id, copy.nodes[1].id);
  assert.equal(copy.paginate, true);
  const fitted = fitNode(copy.nodes[1], { y: 4000 }, canvasContentHeight(copy));
  assert.equal(fitted.y + fitted.height, 3510);
  assert.equal(pageCopy({...copy, height: 9050}, 0), null);
  assert.equal(pageCopy({...copy, height: 4000}, 0), null);
});
