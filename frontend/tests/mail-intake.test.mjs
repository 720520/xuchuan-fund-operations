import test from 'node:test';
import assert from 'node:assert/strict';
import { intakeStatus, canConfirmIntake } from '../src/mail-intake.ts';

test('completion is scoped to the current snapshot and distinguishes outstanding work', () => {
  const state = { mail_count: 1, pending: 0, candidates: [], completion: null, can_complete: true, snapshot: 'new', has_followup: true };
  assert.equal(intakeStatus(state), '待核对整理结果');
  assert.equal(canConfirmIntake(state, 'old', false), false);
  assert.equal(canConfirmIntake(state, 'new', false), true);
  assert.equal(canConfirmIntake(state, 'new', true), false);
  assert.equal(canConfirmIntake(state, 'new', false, 'read failed'), false);
  assert.equal(canConfirmIntake({ ...state, can_complete: false }, 'new', false), false);
  const completed = { ...state, completion: { current: true, has_followup: true } };
  assert.equal(intakeStatus(completed), '本轮已整理，保留待跟进');
  assert.equal(canConfirmIntake(completed, 'new', false), false);
  assert.equal(intakeStatus({ ...completed, completion: { current: false } }), '待核对整理结果');
});

test('unknown products remain actionable while known products are being parsed', () => {
  const state = { mail_count: 1, pending: 2, candidates: [{}], completion: null };
  assert.equal(intakeStatus(state), '请确认发现的产品');
  assert.equal(intakeStatus({ ...state, candidates: [] }), '正在整理材料');
  assert.equal(intakeStatus({ ...state, mail_count: 0 }), '等待收件');
});
