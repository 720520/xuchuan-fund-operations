import test from 'node:test';
import assert from 'node:assert/strict';
import { workbenchEntries, filterWorkbench } from '../src/workbench-items.ts';
import { availableSections, sectionForView } from '../src/navigation.ts';

const today = '2026-10-12';
const item = (id, date, extra = {}) => ({ id, source: 'work_item', title: id, business_date: date, target_type: 'product', target_id: 'p', ...extra });
const task = (id, extra = {}) => ({ id, kind: 'missing', status: 'open', payload: {}, ...extra });
const data = groups => ({ groups, counts: { batchable: 1 } });

test('group overlap merges by source record but retains separate attachments', () => {
  const a = item('a', today);
  const mail = id => item(id, '', { source: 'mail', target_type: 'mail', target_id: 'same-mail' });
  const entries = workbenchEntries(data({ today: [a], missing_materials: [a], pending_mail: [mail('m1'), mail('m2')], batchable: [item('summary', '', { source: 'batch' })] }), [], today);
  assert.equal(entries.length, 3);
  assert.ok(entries.find(e => e.key === 'work_item:a').groups.has('missing_materials'));
  assert.equal(entries.filter(e => e.groups.has('batchable')).length, 2);
});

test('resolved records disappear; overdue tasks come first and waiting stays separate', () => {
  const entries = workbenchEntries(data({ today: [item('today', today), item('done', today, { status: 'completed' })], waiting_external: [item('waiting', '2026-10-01', { status: 'waiting' })] }), [task('overdue', { payload: { due_date: '2026-10-10' } }), task('resolved', { status: 'resolved' })], today);
  assert.equal(entries.length, 3);
  assert.equal(entries[0].key, 'task:overdue');
  assert.deepEqual(filterWorkbench(entries, 'today', '', today).map(e => e.key), ['work_item:today']);
  assert.deepEqual(filterWorkbench(entries, 'waiting_external', '', today).map(e => e.key), ['work_item:waiting']);
});

test('future filter respects seven-day bounds and combines with type filters', () => {
  const entries = workbenchEntries(data({ next_7_days: [item('tomorrow', '2026-10-13'), item('last', '2026-10-19'), item('outside', '2026-10-20')] }), [task('missing', { payload: { due_date: '2026-10-14' } }), task('no-date')], today);
  assert.equal(filterWorkbench(entries, 'next_7_days', '', today).length, 3);
  assert.deepEqual(filterWorkbench(entries, 'next_7_days', 'missing_materials', today).map(e => e.key), ['task:missing']);
});

test('six sections retain all existing views for administrators', () => {
  const sections = availableSections({ read: true, admin: true, archive: true, member: true, investor_read: true });
  assert.equal(sections.length, 6);
  assert.equal(sections.flatMap(s => s.views).length, 15);
  assert.equal(sectionForView("workbench").id, "work");
  assert.equal(sectionForView('weekly-reports').id, 'products');
  assert.equal(sectionForView('system-update').id, 'settings');
  assert.ok(sections.flatMap(s => s.views).some(v => v.id === 'system-update'));
  assert.equal(sectionForView('product-detail').id, 'products');
  assert.equal(sectionForView('nav').id, 'products');
  assert.equal(sectionForView('opening').id, 'business');
  assert.equal(sectionForView('library').id, 'archive');
  assert.deepEqual(sections.find(s => s.id === 'archive').views.map(v => v.id), ['library', 'upload']);
});

test('archive readers retain audit and opening access without admin or investor access', () => {
  const sections = availableSections({ read: true, archive: true });
  assert.deepEqual(sections.find(s => s.id === 'settings').views.map(v => v.id), ['audit']);
  assert.deepEqual(sections.find(s => s.id === 'business').views.map(v => v.id), ['opening']);
  assert.ok(!sections.flatMap(s => s.views).some(v => v.id === 'exceptions'));
  assert.deepEqual(availableSections({ read: true }).map(s => s.id), ['work', 'products']);
});

test('same-day reminders keep local deadline order before untimed entries', () => {
  const early = item('z', today, { due_at: today + 'T09:30+08:00' });
  const later = item('a', today, { due_at: today + 'T15:00+08:00' });
  const entries = workbenchEntries(data({ today: [later, item('b', today), early] }), [], today);
  assert.deepEqual(entries.map(e => e.item.id), ['z', 'a', 'b']);
});
