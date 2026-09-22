import test from 'node:test';
import assert from 'node:assert/strict';
import {productTotal, platformUrl, upcomingProducts} from '../src/product-overview.ts';
const share = (name, nav = '1.2000') => ({id:name,name,latest:{unit_nav:nav,total_shares:'10000',valuation_date:'2026-09-18'}});

test('product cards use only the explicit total without summing A/B', () => {
  const total=share('总', '0.9912');
  assert.equal(productTotal({shares:[share('A'),total,share('B')]}),total);
  assert.equal(productTotal({shares:[share('A'),share('B')]}),null);
  assert.equal(productTotal({shares:[share('A')]}),null);
});
test('missing or ambiguous total never falls back to another class', () => {
  assert.equal(productTotal({shares:[]}),null);
  assert.equal(productTotal({shares:[share('总'),share('总份额')]}),null);
  assert.equal(productTotal({shares:[{...share('总'),latest:null},share('A')]}).latest,null);
  assert.equal(productTotal({shares:[share(' TOTAL ')]}).name,' TOTAL ');
});
test('custodian links only allow safe HTTPS navigation', () => {
  for (const invalid of [null,'javascript:alert(1)','http://example.com','https://user:pw@example.com']) assert.equal(platformUrl(invalid),null);
  assert.equal(platformUrl('https://example.com/manager'),'https://example.com/manager');
});
test('upcoming opening dates include today and exclude stale or unconfigured products', () => {
  const products=[{name:'past',next_open_date:'2026-09-20'},{name:'today',next_open_date:'2026-09-21'},{name:'next',next_open_date:'2026-09-27'},{name:'later',next_open_date:'2026-09-28'},{name:'none',next_open_date:null}];
  assert.deepEqual(upcomingProducts(products,'2026-09-21').map(p=>p.name),['today','next']);
});
