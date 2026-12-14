/**
 * Move signal — read-only access to the scored exchange filings.
 *
 * The Python scorer (`python3 -m move_signal.materiality --live`) writes its
 * results to Turso, in tables prefixed move_signal_ (move_signal/store.py).
 * This module only reads them: it never writes, and it never touches CATALAN.
 * The scorer copies each filing's company, headline and link into its own
 * rows, so nothing here depends on CATALAN's store.
 *
 * An attention list: it never says buy, sell or a price target.
 * Design: wiki/concepts/move_signal.md.
 */
export const TABLES = {
  materiality: 'move_signal_materiality',
  prompts: 'move_signal_prompts',
};
const MAX_ROWS = 2000;
const EMPTY = { available: false, prompts: [], prompt: null, filings: [] };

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
