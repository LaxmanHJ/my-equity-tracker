import { test } from 'node:test';
import assert from 'node:assert/strict';
import { planGapWrites, pickSicilianPeers, toDay } from '../src/services/priceGapPlan.js';

const W = { from: '2026-08-05', to: '2026-11-11' };

test('toDay strips Angel time offsets', () => {
  assert.equal(toDay('2026-08-05T00:00:00+05:30'), '2026-08-05');
  assert.equal(toDay('2026-08-05'), '2026-08-05');
});

test('planGapWrites keeps only missing dates inside the window', () => {
  const fetched = [
    { date: '2026-08-04T00:00:00+05:30', close: 1 }, // before window
    { date: '2026-08-05T00:00:00+05:30', close: 2 }, // already stored
    { date: '2026-08-06T00:00:00+05:30', close: 3 }, // missing
    { date: '2026-11-12T00:00:00+05:30', close: 4 }, // after window
  ];
  const out = planGapWrites(fetched, ['2026-08-05'], W);
  assert.deepEqual(out.map((b) => b.date), ['2026-08-06']);
});

test('planGapWrites de-duplicates and sorts', () => {
  const fetched = [
    { date: '2026-08-07', close: 2 },
    { date: '2026-08-06', close: 1 },
    { date: '2026-08-07T00:00:00+05:30', close: 9 },
  ];
  const out = planGapWrites(fetched, [], W);
  assert.deepEqual(out.map((b) => b.date), ['2026-08-06', '2026-08-07']);
  assert.equal(out[1].close, 2);
});

test('planGapWrites writes nothing when the window is already full', () => {
  const fetched = [{ date: '2026-08-06' }, { date: '2026-08-07' }];
  assert.equal(planGapWrites(fetched, ['2026-08-06', '2026-08-07'], W).length, 0);
});

test('pickSicilianPeers mirrors the engine: same industry, capped, holdings excluded', () => {
  const rows = [
    { symbol: 'INFY', industry: 'IT' },
    { symbol: 'TCS', industry: 'IT' },
    { symbol: 'TANLA', industry: 'IT' },
    { symbol: 'WIPRO', industry: 'IT' },
    { symbol: 'HCLTECH', industry: 'IT' },
    { symbol: 'TATASTEEL', industry: 'Metals' },
  ];
  const peers = pickSicilianPeers(rows, ['INFY', 'TANLA'], 2);
  // INFY's first 2 peers: TCS, TANLA(holding, counted but excluded) → TCS
  // TANLA's first 2 peers: INFY(holding), TCS → TCS
  assert.deepEqual(peers, ['TCS']);
});

test('pickSicilianPeers ignores holdings with no industry', () => {
  assert.deepEqual(pickSicilianPeers([{ symbol: 'X', industry: 'A' }], ['NOPE'], 20), []);
});
