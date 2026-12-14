/**
 * Move signal — read-only access to the scored exchange filings.
 *
 * The Python scorer (`python3 -m move_signal.materiality --live`) writes its
 * results to the local SQLite file move_signal/move_signal.db (gitignored).
 * This module only reads that file: it never writes, and it never touches
 * CATALAN's store or Turso. The scorer copies each filing's company, headline
 * and link into its own file, so nothing here depends on CATALAN.
 *
 * An attention list: it never says buy, sell or a price target.
 * Design: wiki/concepts/move_signal.md.
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createClient } from '@libsql/client';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
export const DEFAULT_DB_PATH =
  process.env.MOVE_SIGNAL_DB_PATH || path.join(ROOT, 'move_signal', 'move_signal.db');
const MAX_ROWS = 2000;
const EMPTY = { available: false, prompts: [], prompt: null, filings: [] };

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
 * newest first, plus the list of prompt versions present in the file.
 */
export async function getScoredFilings({ prompt, dbPath = DEFAULT_DB_PATH } = {}) {
  if (!fs.existsSync(dbPath)) return EMPTY;
  const db = createClient({ url: `file:${dbPath}` });
  try {
    const tables = new Set(
      (await db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")).rows.map((r) => r.name),
    );
    if (!tables.has('materiality')) return EMPTY;
    const cols = new Set((await db.execute('PRAGMA table_info(materiality)')).rows.map((r) => r.name));
    const hasLabels = tables.has('prompts');

    const prompts = (
      await db.execute(
        `SELECT m.prompt_hash AS hash, ${hasLabels ? 'p.version' : 'NULL'} AS version, COUNT(*) AS n,
                MIN(substr(m.announced_at, 1, 10)) AS first_day, MAX(substr(m.announced_at, 1, 10)) AS last_day,
                MAX(m.scored_at_ist) AS last_scored, SUM(m.cost_usd) AS cost_usd
         FROM materiality m ${hasLabels ? 'LEFT JOIN prompts p ON p.prompt_hash = m.prompt_hash' : ''}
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

    const details = ['company', 'headline', 'attachment_url']
      .map((c) => (cols.has(c) ? c : `NULL AS ${c}`))
      .join(', ');
    const rows = (
      await db.execute({
        sql: `SELECT symbol, announced_at, category, scope, input_kind, materiality, direction, reason,
                     evidence_quote, checks, ${details}
              FROM materiality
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
  } finally {
    db.close();
  }
}
