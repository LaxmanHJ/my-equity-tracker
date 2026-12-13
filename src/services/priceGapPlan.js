/**
 * Pure helpers for scripts/backfill-price-gaps.mjs.
 *
 * Kept free of DB / network imports so they can be unit-tested offline
 * (tests/priceGapPlan.test.mjs).
 */

/** Normalise an Angel / DB date (ISO with offset, or YYYY-MM-DD) to YYYY-MM-DD. */
export function toDay(d) {
  return typeof d === 'string' ? d.slice(0, 10) : new Date(d).toISOString().slice(0, 10);
}

/**
 * Decide which fetched bars actually need writing.
 *
 * @param {Array<{date:string}>} fetched  bars returned by the broker for the window
 * @param {Iterable<string>} storedDates  dates already in price_history for the symbol
 * @param {{from:string, to:string}} window  inclusive YYYY-MM-DD bounds
 * @returns {Array} bars inside the window whose date is not stored yet,
 *                  de-duplicated by date and sorted ascending.
 */
export function planGapWrites(fetched, storedDates, { from, to }) {
  const have = new Set([...storedDates].map(toDay));
  const seen = new Set();
  const out = [];
  for (const bar of fetched) {
    const day = toDay(bar.date);
    if (day < from || day > to) continue;
    if (have.has(day) || seen.has(day)) continue;
    seen.add(day);
    out.push({ ...bar, date: day });
  }
  out.sort((a, b) => a.date.localeCompare(b.date));
  return out;
}

/**
 * Mirror the peer selection in quant_engine/sicilian/engine.py::_score_sector_rotation:
 * for each holding, the first `perIndustry` other symbols (in stock_fundamentals
 * row order) that share its industry.
 *
 * @param {Array<{symbol:string, industry:string}>} rows  stock_fundamentals rows, in query order
 * @param {string[]} holdings  clean holding symbols (no .NS)
 * @param {number} perIndustry  cap per holding (engine uses 20)
 * @returns {string[]} unique peer symbols, holdings excluded
 */
export function pickSicilianPeers(rows, holdings, perIndustry = 20) {
  const industryOf = new Map();
  for (const r of rows) {
    if (r.industry != null && !industryOf.has(r.symbol)) industryOf.set(r.symbol, r.industry);
  }
  const holdingSet = new Set(holdings);
  const peers = new Set();
  for (const h of holdings) {
    const ind = industryOf.get(h);
    if (!ind) continue;
    let taken = 0;
    for (const [sym, i] of industryOf) {
      if (taken >= perIndustry) break;
      if (i !== ind || sym === h) continue;
      taken += 1; // the engine counts holdings among peers too
      if (!holdingSet.has(sym)) peers.add(sym);
    }
  }
  return [...peers];
}
