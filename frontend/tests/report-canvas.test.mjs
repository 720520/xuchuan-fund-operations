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
