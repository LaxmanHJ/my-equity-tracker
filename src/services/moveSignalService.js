/**
 * Move signal — read-only access to the scored exchange filings.
 *
 * The Python scorer (`python3 -m move_signal.materiality --live`) writes its
 * results to Turso, in tables prefixed move_signal_ (move_signal/store.py).
 * This module only reads them: it never writes, and it never touches CATALAN.
 * The scorer copies each filing's company, headline and link into its own
 * rows, so nothing here depends on CATALAN's store. The results calendar (M2,
 * move_signal/results_calendar.py) is read the same way.
 *
 * An attention list: it never says buy, sell or a price target.
 * Design: wiki/concepts/move_signal.md.
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const TABLES = {
  materiality: 'move_signal_materiality',
  prompts: 'move_signal_prompts',
  calendar: 'move_signal_events_calendar',
  fetches: 'move_signal_fetches',
};
const MAX_ROWS = 2000;
const EMPTY = { available: false, prompts: [], prompt: null, filings: [] };
export const SOON_SESSIONS = 3;          // "results in the next 3 sessions" (M2)
const STALE_AFTER_HOURS = 48;            // same rule as move_signal/results_calendar.py
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
export const HOLIDAYS_PATH = path.join(ROOT, 'move_signal', 'nse_holidays.json');

let shared;
/** The app's Turso client, loaded on first use: tests pass their own client and never need Turso settings. */
async function appDb() {
  if (!shared) ({ db: shared } = await import('../database/db.js'));
  return shared;
}

async function tableNames(db) {
  return new Set((await db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")).rows.map((r) => r.name));
}

/** Only https links to NSE's own archive hosts (nseindia.com, or nseindia.in since late 2026). */
export function safeLink(url) {
  if (typeof url !== 'string') return null;
  try {
    const u = new URL(url);
    return u.protocol === 'https:' && /(^|\.)nseindia\.(com|in)$/.test(u.hostname) ? u.href : null;
  } catch {
    return null;
  }
}

function parseList(text) {
  try {
    const v = JSON.parse(text ?? '[]');
    return Array.isArray(v) ? v : [];
  } catch {
    return [];
  }
}

/**
 * Scored filings for one prompt version (default: the one used most recently),
 * newest first, plus the list of prompt versions present.
 * `client` is for tests; the app uses its Turso client.
 */
export async function getScoredFilings({ prompt, client } = {}) {
  const db = client ?? (await appDb());
  const tables = await tableNames(db);
  if (!tables.has(TABLES.materiality)) return EMPTY;
  const hasLabels = tables.has(TABLES.prompts);

  const prompts = (
    await db.execute(
      `SELECT m.prompt_hash AS hash, ${hasLabels ? 'p.version' : 'NULL'} AS version, COUNT(*) AS n,
              MIN(substr(m.announced_at, 1, 10)) AS first_day, MAX(substr(m.announced_at, 1, 10)) AS last_day,
              MAX(m.scored_at_ist) AS last_scored, SUM(m.cost_usd) AS cost_usd
       FROM ${TABLES.materiality} m
       ${hasLabels ? `LEFT JOIN ${TABLES.prompts} p ON p.prompt_hash = m.prompt_hash` : ''}
       GROUP BY m.prompt_hash
       ORDER BY last_scored DESC`,
    )
  ).rows.map((r) => ({
    hash: r.hash,
    version: r.version ?? null,
    count: Number(r.n),
    firstDay: r.first_day,
    lastDay: r.last_day,
    lastScored: r.last_scored,
    costUsd: Number(r.cost_usd ?? 0),
  }));

  const chosen = prompts.find((p) => p.hash === prompt) ?? prompts[0] ?? null;
  if (!chosen) return { available: true, prompts, prompt: null, filings: [] };

  const rows = (
    await db.execute({
      sql: `SELECT symbol, announced_at, category, scope, input_kind, materiality, direction, reason,
                   evidence_quote, checks, company, headline, attachment_url
            FROM ${TABLES.materiality}
            WHERE prompt_hash = ?
            ORDER BY announced_at DESC
            LIMIT ${MAX_ROWS}`,
      args: [chosen.hash],
    })
  ).rows;

  const filings = rows.map((r) => ({
    symbol: r.symbol,
    company: r.company ?? null,
    announcedAt: r.announced_at,
    category: r.category ?? null,
    headline: r.headline ?? null,
    link: safeLink(r.attachment_url),
    scope: parseList(r.scope),
    inputKind: r.input_kind,
    materiality: r.materiality ?? null,
    direction: r.direction ?? null,
    reason: r.reason ?? null,
    evidenceQuote: r.evidence_quote ?? null,
    checks: parseList(r.checks),
  }));
  return { available: true, prompts, prompt: chosen, filings };
}

// ── Results calendar (M2) ────────────────────────────────────────────────────

/** NSE equity-market holidays from move_signal/nse_holidays.json (written from NSE's own list). */
export function loadHolidays(file = HOLIDAYS_PATH) {
  const data = JSON.parse(fs.readFileSync(file, 'utf8'));
  return { dates: new Set((data.holidays ?? []).map((h) => h.date)), years: new Set((data.years ?? []).map(Number)) };
}

function addDays(day, n) {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

function isSession(day, hol) {
  const weekday = new Date(`${day}T00:00:00Z`).getUTCDay();
  return weekday !== 0 && weekday !== 6 && !hol.dates.has(day);
}

/** The first n trading days on or after `start` (YYYY-MM-DD). */
export function nextSessions(start, n, hol) {
  const out = [];
  for (let d = start; out.length < n; d = addDays(d, 1)) if (isSession(d, hol)) out.push(d);
  return out;
}

/** 'YYYY-MM-DDTHH:MM:SS+05:30', the IST format the Python side stores. */
function istStamp(date) {
  const s = new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
  }).format(date);
  return `${s.replace(' ', 'T')}+05:30`;
}

/**
 * Results meetings for holdings, watchlist and the NIFTY 500 from today to the
 * third trading day ahead. Weekend meetings in that span count: their results
 * trade in the next session. A meeting no fetch has listed for 48 hours has
 * moved or been dropped, so it is left out. `client`, `now` and `holidays` are for tests.
 */
export async function getUpcomingResults({ client, now = new Date(), holidays } = {}) {
  const db = client ?? (await appDb());
  const hol = holidays ?? loadHolidays();
  const today = istStamp(now).slice(0, 10);
  const sessions = nextSessions(today, SOON_SESSIONS, hol);
  const years = [...new Set(sessions.map((d) => Number(d.slice(0, 4))))];
  const base = { sessions, holidaysUnknownFor: years.filter((y) => !hol.years.has(y)) };
  const tables = await tableNames(db);
  if (!tables.has(TABLES.calendar) || !tables.has(TABLES.fetches)) {
    return { ...base, available: false, lastFetch: null, stale: true, meetings: [] };
  }
  // the last live fetch from NSE, whether or not it found anything new
  const lastFetch = (
    await db.execute(`SELECT MAX(fetched_at) AS t FROM ${TABLES.fetches} WHERE source = 'event_calendar'`)
  ).rows[0]?.t ?? null;
  const cutoff = istStamp(new Date(now.getTime() - STALE_AFTER_HOURS * 3600 * 1000));
  const rows = (
    await db.execute({
      sql: `SELECT symbol, company, event_date, purpose, description, scope FROM ${TABLES.calendar}
            WHERE event_date >= ? AND event_date <= ? AND last_seen_at >= ?
            ORDER BY event_date, symbol`,
      args: [today, sessions[sessions.length - 1], cutoff],
    })
  ).rows;
  const meetings = rows
    .map((r) => ({
      symbol: r.symbol,
      company: r.company ?? null,
      eventDate: r.event_date,
      purpose: r.purpose,
      description: r.description ?? null,
      scope: parseList(r.scope),
    }))
    .filter((m) => m.scope.length);
  return { ...base, available: lastFetch !== null, lastFetch, stale: lastFetch === null || lastFetch < cutoff, meetings };
}
