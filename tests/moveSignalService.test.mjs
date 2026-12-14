/**
 * Tests for the read-only move-signal service (src/services/moveSignalService.js).
 *
 * Each test builds a throwaway SQLite file with the tables the Python scorer
 * keeps in Turso (move_signal/store.py) and passes it in as the client, so
 * nothing here needs Turso or the real data.
 *
 * Run: `npm test`
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createClient } from '@libsql/client';
import { getScoredFilings, safeLink, TABLES } from '../src/services/moveSignalService.js';

const V1 = '47d16bc152087cd5';
const V2 = 'ec607dbaa35534b9';

function tempClient() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'move-signal-'));
  const client = createClient({ url: `file:${path.join(dir, 'store.db')}` });
  return { client, cleanup: () => { client.close(); fs.rmSync(dir, { recursive: true, force: true }); } };
}

async function makeStore({ withPrompts = true } = {}) {
  const { client, cleanup } = tempClient();
  await client.executeMultiple(`
    CREATE TABLE ${TABLES.materiality} (
      symbol TEXT, seq_id TEXT, prompt_hash TEXT, model_id TEXT, announced_at TEXT, category TEXT,
      scope TEXT, input_kind TEXT, materiality TEXT, direction TEXT, reason TEXT, evidence_quote TEXT,
      checks TEXT, input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL, run_id TEXT, scored_at_ist TEXT,
      company TEXT, headline TEXT, attachment_url TEXT
    );
    ${withPrompts ? `CREATE TABLE ${TABLES.prompts} (prompt_hash TEXT PRIMARY KEY, version TEXT NOT NULL);` : ''}
  `);
  const rows = [
    // symbol, seq, prompt, announced, scope, kind, materiality, direction, checks, cost, scored, url
    ['INFY', 's1', V1, '2026-12-10T18:05:00', '["holding","nifty500"]', 'pdf', 'high', 'up', '[]', 0.0007, '2026-12-14T01:40:00', 'https://nsearchives.nseindia.in/corporate/a.pdf'],
    ['TCS', 's2', V1, '2026-12-11T09:00:00', '["nifty500"]', 'headline', 'low', 'unclear', '["quote_not_in_text"]', 0.0005, '2026-12-14T01:41:00', 'javascript:alert(1)'],
    ['BEL', 's3', V2, '2026-12-07T15:00:00', '["nifty500"]', 'pdf', 'high', 'up', '[]', 0.0006, '2026-12-14T09:55:00', 'https://nsearchives.nseindia.com/corporate/b.pdf'],
  ];
  for (const [symbol, seq, hash, at, scope, kind, mat, dir, checks, cost, scored, url] of rows) {
    await client.execute({
      sql: `INSERT INTO ${TABLES.materiality} (symbol, seq_id, prompt_hash, model_id, announced_at, category, scope,
              input_kind, materiality, direction, reason, evidence_quote, checks, cost_usd, run_id, scored_at_ist,
              company, headline, attachment_url)
            VALUES (?, ?, ?, 'gemini-3.5-flash-lite', ?, 'Updates', ?, ?, ?, ?, 'why', 'quote', ?, ?, 'r', ?, ?, ?, ?)`,
      args: [symbol, seq, hash, at, scope, kind, mat, dir, checks, cost, scored,
        `${symbol} Ltd`, `${symbol} Ltd has informed the Exchange about news`, url],
    });
  }
  if (withPrompts) {
    await client.execute({ sql: `INSERT INTO ${TABLES.prompts} VALUES (?, ?), (?, ?)`, args: [V1, 'v1', V2, 'v2'] });
  }
  return { client, cleanup };
}

test('no move-signal tables yet means "not available", not an error', async () => {
  const { client, cleanup } = tempClient();
  try {
    const out = await getScoredFilings({ client });
    assert.equal(out.available, false);
    assert.deepEqual(out.filings, []);
  } finally {
    cleanup();
  }
});

test('defaults to the most recently used prompt and lists every version', async () => {
  const { client, cleanup } = await makeStore();
  try {
    const out = await getScoredFilings({ client });
    assert.equal(out.available, true);
    assert.deepEqual(out.prompts.map((p) => [p.version, p.count]), [['v2', 1], ['v1', 2]]);
    assert.equal(out.prompt.hash, V2);
    assert.deepEqual(out.filings.map((f) => f.symbol), ['BEL']);
  } finally {
    cleanup();
  }
});

test('one prompt\'s filings: newest first, lists parsed, unsafe links dropped', async () => {
  const { client, cleanup } = await makeStore();
  try {
    const out = await getScoredFilings({ client, prompt: V1 });
    assert.deepEqual(out.filings.map((f) => f.symbol), ['TCS', 'INFY']);
    const [tcs, infy] = out.filings;
    assert.deepEqual(infy.scope, ['holding', 'nifty500']);
    assert.deepEqual(tcs.checks, ['quote_not_in_text']);
    assert.equal(infy.link, 'https://nsearchives.nseindia.in/corporate/a.pdf');
    assert.equal(tcs.link, null);
    assert.equal(infy.company, 'INFY Ltd');
    assert.equal(out.prompt.costUsd.toFixed(4), '0.0012');
  } finally {
    cleanup();
  }
});

test('without version labels, filings still read and the version is empty', async () => {
  const { client, cleanup } = await makeStore({ withPrompts: false });
  try {
    const out = await getScoredFilings({ client, prompt: V1 });
    assert.equal(out.prompt.version, null);
    assert.equal(out.filings.length, 2);
  } finally {
    cleanup();
  }
});

test('links: only https to NSE hosts', () => {
  assert.equal(safeLink('https://nsearchives.nseindia.com/corporate/x.pdf'), 'https://nsearchives.nseindia.com/corporate/x.pdf');
  assert.equal(safeLink('https://nsearchives.nseindia.in/corporate/x.pdf'), 'https://nsearchives.nseindia.in/corporate/x.pdf');
  assert.equal(safeLink('http://nsearchives.nseindia.com/x.pdf'), null);
  assert.equal(safeLink('https://nseindia.com.evil.example/x.pdf'), null);
  assert.equal(safeLink('-'), null);
  assert.equal(safeLink(null), null);
});
