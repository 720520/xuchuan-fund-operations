import test from 'node:test';
import assert from 'node:assert/strict';
import { updateTitleHint, candidateDocument } from '../src/nav-evidence.ts';

test('quotes explicit update evidence without treating later receipts as an update', () => {
  const source = { mail_title: '【基金净值（有更新）】SAVH33(A级)', filename: 'nav.xlsx' };
  assert.equal(updateTitleHint(source), '邮件标题标注“有更新”');
  assert.equal(updateTitleHint({ ...source, mail_title: '【估值有更新，以此为准】牡丹' }), '邮件标题标注“估值有更新”');
  assert.equal(updateTitleHint({ ...source, mail_title: '【基金净值】牡丹', received_at: '2026-11-28' }), null);
  assert.equal(updateTitleHint({ ...source, mail_title: '【基金净值（没有更新）】牡丹' }), null);
  assert.equal(updateTitleHint({ ...source, mail_title: null, filename: '【基金净值（有更新）】牡丹.xlsx' }), '附件名称标注“有更新”');
});

test('preview follows the selected observation and uses source evidence for consolidated NAV', () => {
  const old = { document_id: 'old', evidence: [{ document_id: 'old' }] };
  const corrected = { document_id: 'new', evidence: [{ document_id: 'partial' }, { document_id: 'new' }] };
  assert.equal(candidateDocument(old), 'old');
  assert.equal(candidateDocument(corrected), 'new');
  assert.equal(candidateDocument({ document_id: null, evidence: [{ document_id: 'field-source' }] }), 'field-source');
  assert.equal(candidateDocument({ document_id: null, evidence: [] }), undefined);
});
