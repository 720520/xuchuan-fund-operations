import test from 'node:test';
import assert from 'node:assert/strict';
import {valuationAmount,valuationPage,valuationReparseMessage} from '../src/valuation.ts';

test('missing amounts stay missing and signs/scales are explicit',()=>{
  assert.equal(valuationAmount(null),'—');
  assert.equal(valuationAmount('0'),'0.00');
  assert.equal(valuationAmount('12345',10000,true),'+1.23');
  assert.equal(valuationAmount('-12345',1),'-12,345.00');
});

test('reparse feedback distinguishes skipped, failed, invalid, new and reused results', () => {
  const result = {status: 'completed', snapshot_id: 'new', valid: true, reused: false, message: ''};
  assert.match(valuationReparseMessage(result), /本次版本校验通过/);
  assert.match(valuationReparseMessage({...result, reused: true}), /与已有版本一致/);
  assert.match(valuationReparseMessage({...result, valid: false}), /仍有校验差异/);
  assert.equal(valuationReparseMessage({...result, status: 'skipped', message: '权限已变化'}), '权限已变化');
  assert.equal(valuationReparseMessage({...result, status: 'review', snapshot_id: null, message: '原件不可用'}), '原件不可用');
  assert.match(valuationReparseMessage({...result, status: 'queued'}), /正在使用当前规则/);
});
test('holding pages filter before pagination and clamp when product changes',()=>{
  const rows=Array.from({length:94},(_,i)=>({code:String(i),category:'期权'}));
  const result=valuationPage(rows,'期权',99);
  assert.equal(result.pages,7);assert.equal(result.index,6);assert.equal(result.items.length,4);
  assert.equal(valuationPage(rows,'股票',2).total,0);
});
