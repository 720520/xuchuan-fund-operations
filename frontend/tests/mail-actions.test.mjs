import assert from 'node:assert/strict';
import test from 'node:test';
import { mailClassificationPayload } from '../src/mail-actions.ts';

test('修改分类保留正在跟进的事项，已归档邮件不重新生成待办', () => {
  const active = { revision: 3, status: 'received', handling_mode: 'task', action: { suggested_action: '等待确认书' } };
  assert.deepEqual(mailClassificationPayload(active, 'investor_redemption'), {
    revision: 3, category: 'investor_redemption', handling_mode: 'task', suggested_action: '等待确认书',
  });
  assert.equal(mailClassificationPayload({ ...active, status: 'completed' }, 'other').handling_mode, 'receipt');
  assert.equal(mailClassificationPayload({ ...active, status: 'completed' }, 'other').suggested_action, null);
});

test('净值分类使用接收方式，归档不借用会停止解析的分类方式', () => {
  const result = mailClassificationPayload({ revision: 1, status: 'pending', handling_mode: 'pending' }, 'nav_valuation');
  assert.equal(result.handling_mode, 'receipt');
  assert.equal(result.category, 'nav_valuation');
});
