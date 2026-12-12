#!/usr/bin/env node
/**
 * Fill holes in price_history for a date window, writing ONLY the missing dates.
 *
 * Why this exists: backfill-angel-15y.mjs DELETEs a symbol and rewrites its full
 * 15-year history, which costs one write per stored row (plus the delete). That
 * pattern is what exhausted the Turso free-tier 10M-writes/month quota in
 * Aug 2026. This script reads what is already stored (reads are cheap), fetches
 * the window from Angel One, and inserts only the dates that are absent.
 *
 * Safe by default:
 *   - DRY RUN unless --apply is passed: prints, per symbol, how many bars it
 *     would write, and the total, then exits without touching the database.
 *   - Never DELETEs or REPLACEs: INSERT OR IGNORE on (symbol, date), so existing
 *     rows are never rewritten.
 *   - --max-writes (default 50000) refuses to apply if the planned total is larger.
 *   - After writing, reads back the row count per symbol in the window.
 *
 * Usage:
 *   # 1) see the plan (no writes) for the 15 portfolio holdings
 *   node scripts/backfill-price-gaps.mjs --from 2026-08-05 --to 2026-12-11
 *   # 2) include the sector-rotation peers SICILIAN compares each holding with
 *   node scripts/backfill-price-gaps.mjs --from 2026-08-05 --to 2026-12-11 --with-peers
 *   # 3) write it, refusing if more than 30,000 rows would be written
 *   node scripts/backfill-price-gaps.mjs --from 2026-08-05 --to 2026-12-11 --with-peers --apply --max-writes 30000
 *
 * Other options: --symbols A,B,C (replaces the holdings list), --file syms.txt,
 *                --throttle-ms 400 (pause between Angel calls).
 */
import 'dotenv/config';
import { readFileSync } from 'fs';
import { createClient } from '@libsql/client';
import { fetchDailyOHLC } from '../src/services/angelOneHistorical.js';
import { portfolio } from '../src/config/portfolio.js';
import { planGapWrites, pickSicilianPeers } from '../src/services/priceGapPlan.js';

const args = process.argv.slice(2);
const has = (flag) => args.includes(flag);
const val = (flag) => { const i = args.indexOf(flag); return i !== -1 ? args[i + 1] : null; };

const FROM = val('--from');
const TO = val('--to');
const APPLY = has('--apply');
const WITH_PEERS = has('--with-peers');
const MAX_WRITES = Number(val('--max-writes') ?? 50000);
const THROTTLE_MS = Number(val('--throttle-ms') ?? 400);
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

if (!DATE_RE.test(FROM ?? '') || !DATE_RE.test(TO ?? '') || FROM > TO) {
  console.error('Usage: --from YYYY-MM-DD --to YYYY-MM-DD (from <= to) [--with-peers] [--apply] [--max-writes N]');
  process.exit(2);
}
if (!Number.isFinite(MAX_WRITES) || MAX_WRITES < 0) {
  console.error('--max-writes must be a non-negative number');
  process.exit(2);
}

const db = createClient({
  url: process.env.TURSO_DATABASE_URL,
  authToken: process.env.TURSO_AUTH_TOKEN,
});

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const INSERT_SQL =
  'INSERT OR IGNORE INTO price_history (symbol, date, open, high, low, close, volume) VALUES (?, ?, ?, ?, ?, ?, ?)';
const CHUNK = 500;

function baseSymbols() {
  const list = val('--symbols');
  if (list) return list.split(',').map((s) => s.trim().toUpperCase()).filter(Boolean);
  const file = val('--file');
  if (file) {
    return readFileSync(file, 'utf8').split(/[\r\n,]+/).map((s) => s.trim().toUpperCase()).filter(Boolean);
  }
  return portfolio.map((p) => p.displaySymbol);
}

async function storedDates(sym) {
  const res = await db.execute({
    sql: 'SELECT date FROM price_history WHERE symbol = ? AND date BETWEEN ? AND ?',
    args: [sym, FROM, TO],
  });
  return res.rows.map((r) => r.date);
}

(async () => {
  const holdings = baseSymbols();
  let symbols = [...holdings];
  if (WITH_PEERS) {
    // Same query (and row order) as quant_engine/data/loader.py::load_industry_map.
    const res = await db.execute('SELECT symbol, industry FROM stock_fundamentals WHERE industry IS NOT NULL');
    const peers = pickSicilianPeers(res.rows.map((r) => ({ symbol: r.symbol, industry: r.industry })), holdings, 20);
    symbols = [...holdings, ...peers];
    console.log(`Peers added for sector rotation: ${peers.length}`);
  }

  console.log(`\nPrice gap backfill ${APPLY ? '(APPLY — will write missing dates only)' : '(DRY RUN — no writes)'}`);
  console.log(`Window ${FROM} → ${TO} | symbols ${symbols.length} | write cap ${MAX_WRITES}\n`);

  const plan = [];
  const failed = [];
  for (const sym of symbols) {
    try {
      const fetched = await fetchDailyOHLC(sym, FROM, TO);
      const have = await storedDates(sym);
      const missing = planGapWrites(fetched, have, { from: FROM, to: TO });
      plan.push({ sym, fetched: fetched.length, stored: have.length, missing });
      console.log(`  ${sym.padEnd(14)} fetched ${String(fetched.length).padStart(4)}  stored ${String(have.length).padStart(4)}  to write ${String(missing.length).padStart(4)}`);
    } catch (e) {
      failed.push(sym);
      console.warn(`  ${sym.padEnd(14)} skipped: ${e.message}`);
    }
    await sleep(THROTTLE_MS);
  }

  const total = plan.reduce((n, p) => n + p.missing.length, 0);
  console.log(`\nPlanned writes: ${total} rows across ${plan.filter((p) => p.missing.length).length} symbol(s)`);
  if (failed.length) console.log(`Skipped (fetch failed): ${failed.join(', ')}`);

  if (!APPLY) {
    console.log('\nDry run only. Re-run with --apply to write these rows.');
    process.exit(0);
  }
  if (total > MAX_WRITES) {
    console.error(`\nRefusing to write: ${total} planned rows exceeds --max-writes ${MAX_WRITES}.`);
    process.exit(1);
  }

  let written = 0;
  for (const p of plan) {
    if (!p.missing.length) continue;
    for (let i = 0; i < p.missing.length; i += CHUNK) {
      const stmts = p.missing.slice(i, i + CHUNK).map((b) => ({
        sql: INSERT_SQL,
        args: [p.sym, b.date, b.open ?? null, b.high ?? null, b.low ?? null, b.close ?? null, b.volume ?? null],
      }));
      await db.batch(stmts, 'write');
    }
    written += p.missing.length;
    // Read back: every planned date should now be stored.
    const after = await storedDates(p.sym);
    const ok = after.length >= p.stored + p.missing.length;
    console.log(`  ${p.sym.padEnd(14)} wrote ${p.missing.length}; window now ${after.length} rows${ok ? '' : '  ⚠ fewer than expected'}`);
  }
  console.log(`\nDone: ${written} rows sent (INSERT OR IGNORE; nothing deleted or replaced).`);
  process.exit(0);
})().catch((err) => {
  console.error('FATAL:', err.message);
  process.exit(1);
});
