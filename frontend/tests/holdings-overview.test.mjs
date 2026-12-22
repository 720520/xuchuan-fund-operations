import test from 'node:test';
import assert from 'node:assert/strict';
import { aggregateHoldings, fundingRows, holdingRows, portfolioStats, selectScope, total } from '../src/holdings-overview.ts';

const holding = (code, category, amount, direction = null, overrides = {}) => ({
  code, name: code, category, market_value: amount, direction, currency: 'CNY', quantity: '2',
  valuation_gain: '1', account_group: '', ...overrides,
});
const product = (id, holdings = [], currency = 'CNY') => ({ id, code: id, name: id, currency, status: 'ready',
  snapshot: { id, date: '2026-11-19', summary: { net_assets: '1000' }, holdings, accounts: [] },
});

test('coverage excludes missing snapshots; known empty categories are zero', () => {
  const missing = { ...product('missing'), snapshot: null, status: 'missing' };
  assert.equal(portfolioStats([missing]).security, null);
  assert.equal(portfolioStats([product('empty')]).security, 0);
  const s = portfolioStats([product('a', [holding('1102.01.01.600000 SH', '股票', '200')]), missing]);
  assert.equal(s.net, 1000);
  assert.equal(s.security, 200);
  assert.equal(s.covered.length, 1);
  assert.equal(total(['100', null]), null);
  assert.equal(total(['100', 'invalid']), null);
  assert.equal(total(['0.1', '0.2']), 0.3);
  assert.equal(total(['10000000000000000.01', '-10000000000000000', '0.02']), 0.03);
  assert.equal(total([1e-7, 2e-7]), 3e-7);
});

test('futures preserve gross multi-direction exposures without netting', () => {
  const s = portfolioStats([product('a', [holding('3102.01.01.IC2612 CFX', '期货', '1000', '买方')]),
    product('b', [holding('3102.02.01.IC2612 CFX', '期货', '-800', '卖方')])]);
  assert.equal(s.future, 1800);
  assert.equal(s.long, 1000);
  assert.equal(s.short, 800);
  assert.equal(aggregateHoldings(s.rows).length, 2);
  assert.equal(s.security, 0);
});

test('aggregation respects exchange, product and currency and preserves unknown gains', () => {
  const h = holding('1102.01.01.600000 SH', '股票', '200');
  const a = product('a', [h]), b = product('b', [{ ...h, valuation_gain: null }]);
  const merged = aggregateHoldings(holdingRows([a, b]));
  assert.equal(merged.length, 1);
  assert.equal(merged[0].amount, 400);
  assert.equal(merged[0].gain, null);
  assert.equal(aggregateHoldings(holdingRows([a, b]), true).length, 2);
  assert.equal(aggregateHoldings(holdingRows([a, product('usd', [h], 'USD')])).length, 2);
  assert.equal(aggregateHoldings(holdingRows([a, product('exchange', [{ ...h, code: '1102.01.01.600000 SZ' }])])).length, 2);
});

test('options infer only explicit rights/obligations and keep unknown directions visible', () => {
  const p = product('a', [holding('3102.F2.01.LC2701-P-87000 GEX', '期权', '100', null, { account_group: '广期所_商品期权_权利仓' }),
    holding('3102.85.01.AG2701C11500 SQ', '期权', '-80', '卖方'),
    holding('unknown', '期权', '40')]);
  const s = portfolioStats([p]);
  assert.equal(s.buy, 100);
  assert.equal(s.sell, 80);
  assert.equal(s.unknownDirections, 1);
  assert.equal(s.rows[0].directionInferred, true);
  assert.equal(s.rows[2].direction, null);
  assert.deepEqual(fundingRows([p]), []);
});

test('currency follows the selected products and never combines different currencies', () => {
  const cny = product('local'), usd = product('foreign', [], 'USD');
  const onlyUsd = selectScope([cny, usd], ['foreign'], 'CNY');
  assert.deepEqual(onlyUsd.currencies, ['USD']);
  assert.equal(onlyUsd.activeCurrency, 'USD');
  assert.deepEqual(onlyUsd.scoped, [usd]);
  assert.deepEqual(selectScope([cny, usd], null, 'CNY').scoped, [cny]);
  assert.deepEqual(selectScope([cny, usd], [], 'CNY').scoped, []);
});

test('unclassified options and futures do not imply zero on either unobserved side', () => {
  const s = portfolioStats([product('a', [holding('IC', '期货', '-35'), holding('X', '期权', '30'),
    holding('Y', '期权', '-50', '卖方')])]);
  assert.deepEqual([s.unknownOptions, s.unknownFutures], [1, 1]);
  assert.deepEqual([s.long, s.short, s.buy, s.sell], [null, null, null, 50]);
  assert.equal(s.future, 35);
});

test('same-side futures use gross value, while signed security sums retain decimal precision', () => {
  const s = portfolioStats([product('a', [holding('IC', '期货', '120', '买方'), holding('IC', '期货', '-100', '买方'),
    holding('A', '股票', '10000000000000000.01'), holding('B', '股票', '-10000000000000000'), holding('C', '股票', '0.02')])]);
  assert.equal(s.long, 220);
  assert.equal(aggregateHoldings(s.futures)[0].amount, s.future);
  assert.equal(s.security, 0.03);
});
