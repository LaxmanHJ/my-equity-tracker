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
import {
  getScoredFilings, getUpcomingResults, loadHolidays, nextSessions, safeLink, TABLES,
} from '../src/services/moveSignalService.js';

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

// ── Results calendar (M2) ────────────────────────────────────────────────────

const HOL = { dates: new Set(['2027-01-26']), years: new Set([2027]) };     // Republic Day, a Tuesday

async function makeCalendar(rows, fetches = [['event_calendar', '2027-01-22T07:00:00+05:30']]) {
  const { client, cleanup } = tempClient();
  await client.execute(`CREATE TABLE ${TABLES.calendar} (
    symbol TEXT, event_date TEXT, purpose TEXT NOT NULL, description TEXT, company TEXT, scope TEXT,
    fetched_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, PRIMARY KEY (symbol, event_date))`);
  await client.execute(`CREATE TABLE ${TABLES.fetches} (
    source TEXT NOT NULL, fetched_at TEXT NOT NULL, window_from TEXT, window_to TEXT,
    rows_seen INTEGER, rows_kept INTEGER, PRIMARY KEY (source, fetched_at))`);
  for (const r of rows) {
    await client.execute({ sql: `INSERT INTO ${TABLES.calendar} VALUES (?, ?, 'Financial Results', NULL, ?, ?, ?, ?)`, args: r });
  }
  for (const f of fetches) {
    await client.execute({ sql: `INSERT INTO ${TABLES.fetches} (source, fetched_at) VALUES (?, ?)`, args: f });
  }
  return { client, cleanup };
}

test('trading days skip weekends and NSE holidays', () => {
  assert.deepEqual(nextSessions('2027-01-22', 3, HOL), ['2027-01-22', '2027-01-25', '2027-01-27']);
  assert.deepEqual(nextSessions('2027-01-23', 1, HOL), ['2027-01-25']);
});

test('the holiday file holds NSE\'s 2026 list', () => {
  const hol = loadHolidays();
  assert.ok(hol.years.has(2026));
  assert.ok(hol.dates.has('2026-12-25') && hol.dates.has('2026-01-26'));
});

test('no calendar table yet means "not available"', async () => {
  const { client, cleanup } = tempClient();
  try {
    const out = await getUpcomingResults({ client, holidays: HOL, now: new Date('2027-01-22T03:30:00Z') });
    assert.equal(out.available, false);
    assert.deepEqual(out.meetings, []);
    assert.deepEqual(out.sessions, ['2027-01-22', '2027-01-25', '2027-01-27']);
  } finally {
    cleanup();
  }
});

test('results soon: next 3 trading days, weekend meetings kept, stale and out-of-scope rows dropped', async () => {
  const fresh = '2027-01-22T07:00:00+05:30';
  const old = '2027-01-18T07:00:00+05:30';
  const { client, cleanup } = await makeCalendar([
    ['INFY', '2027-01-23', 'Infosys Ltd', '["holding","nifty500"]', fresh, fresh],   // Saturday
    ['TCS', '2027-01-26', 'TCS Ltd', '["nifty500"]', fresh, fresh],                 // holiday
    ['ABC', '2027-01-27', 'ABC Ltd', '["watchlist"]', fresh, fresh],                // 3rd trading day
    ['LATE', '2027-01-28', 'Late Ltd', '["nifty500"]', fresh, fresh],               // 4th: outside
    ['MOVED', '2027-01-25', 'Moved Ltd', '["nifty500"]', old, old],                 // not seen for 4 days
    ['OUT', '2027-01-25', 'Out Ltd', '[]', fresh, fresh],                           // outside scope
    ['PAST', '2027-01-21', 'Past Ltd', '["nifty500"]', fresh, fresh],               // yesterday
  ]);
  try {
    // 09:00 IST on Friday 22 Jan 2027
    const out = await getUpcomingResults({ client, holidays: HOL, now: new Date('2027-01-22T03:30:00Z') });
    assert.equal(out.available, true);
    assert.equal(out.stale, false);
    assert.equal(out.lastFetch, fresh);
    assert.deepEqual(out.holidaysUnknownFor, []);
    assert.deepEqual(out.meetings.map((m) => [m.symbol, m.eventDate]),
      [['INFY', '2027-01-23'], ['TCS', '2027-01-26'], ['ABC', '2027-01-27']]);
    assert.deepEqual(out.meetings[0].scope, ['holding', 'nifty500']);

    // three days later with no new fetch: everything is stale and dropped
    const later = await getUpcomingResults({ client, holidays: HOL, now: new Date('2027-01-25T03:30:00Z') });
    assert.equal(later.stale, true);
    assert.deepEqual(later.meetings, []);

    // a year whose holidays are not loaded is flagged
    const next = await getUpcomingResults({ client, holidays: HOL, now: new Date('2028-01-03T03:30:00Z') });
    assert.deepEqual(next.holidaysUnknownFor, [2028]);
  } finally {
    cleanup();
  }
});

test('"last fetched" is the last live fetch, even one that saved nothing; a loaded file does not count', async () => {
  const quiet = await makeCalendar([], [['event_calendar', '2027-03-01T07:00:00+05:30']]);
  try {
    const out = await getUpcomingResults({ client: quiet.client, holidays: HOL, now: new Date('2027-03-01T03:30:00Z') });
    assert.equal(out.available, true);
    assert.equal(out.stale, false);
    assert.equal(out.lastFetch, '2027-03-01T07:00:00+05:30');
  } finally {
    quiet.cleanup();
  }
  const fileOnly = await makeCalendar([], [['event_calendar_file', '2027-03-01T07:00:00+05:30']]);
  try {
    const out = await getUpcomingResults({ client: fileOnly.client, holidays: HOL, now: new Date('2027-03-01T03:30:00Z') });
    assert.equal(out.available, false);
    assert.equal(out.lastFetch, null);
  } finally {
    fileOnly.cleanup();
  }
});
