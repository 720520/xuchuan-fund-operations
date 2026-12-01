import test from 'node:test';
import assert from 'node:assert/strict';
import {valuationAmount,valuationPage} from '../src/valuation.ts';

test('missing amounts stay missing and signs/scales are explicit',()=>{
  assert.equal(valuationAmount(null),'—');
  assert.equal(valuationAmount('0'),'0.00');
  assert.equal(valuationAmount('12345',10000,true),'+1.23');
  assert.equal(valuationAmount('-12345',1),'-12,345.00');
});
test('holding pages filter before pagination and clamp when product changes',()=>{
  const rows=Array.from({length:94},(_,i)=>({code:String(i),category:'期权'}));
  const result=valuationPage(rows,'期权',99);
  assert.equal(result.pages,7);assert.equal(result.index,6);assert.equal(result.items.length,4);
  assert.equal(valuationPage(rows,'股票',2).total,0);
});
