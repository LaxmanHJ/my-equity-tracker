/**
 * Risk Management Configuration — monitoring and alerting only.
 *
 * Based on wiki research:
 *   - Stop-loss: Lopez de Prado triple-barrier (volatility-scaled) + Chandelier trailing
 *     See `wiki/papers/lopez_de_prado_afml_2018.md` Ch.3
 *
 * Position sizing, execution, conviction gates and the paper-trading flag
 * were removed on 2026-12-14 with the trading path
 * (wiki/concepts/retired_engine_2026_12.md).
 *
 * All thresholds live here so they can be tuned from one place.
 */

export const riskLimits = {
  stopLoss: {
    // Volatility-scaled initial stop (Lopez de Prado)
    // stop = entry - (volMultiplier × σ_20 × entry)
    volMultiplier: 2.5,
    volWindow: 20,          // rolling days for σ calculation

    // Chandelier trailing stop (industry standard for trend-following)
    // stop = highest_high_last_N - (atrMultiplier × ATR_14)
    atrMultiplier: 3.0,
    atrWindow: 14,
    trailWindow: 22,

    // If current price <= stop, alert is triggered.
    // Use the HIGHER of the two stops (more protective).
    method: 'hybrid',       // 'volatility' | 'chandelier' | 'hybrid'
  },

  portfolio: {
    // Halt all new orders if portfolio down this % from previous close in one day
    dailyCircuitBreakerPct: 2.0,

    // No single sector > this % of total portfolio value
    maxSectorConcentrationPct: 25.0,
  },
};

/**
 * Fund (new multi-sleeve book) limits — 2026-07-25.
 *
 * Motivated directly by the legacy book's failure mode: TATAELXSI was 38.7%
 * of capital at cost and its −50% move accounted for the entire −19.9% book
 * loss. A 15% cap would have held that damage to ~40% of what it was.
 * Measurement and alerting only — nothing here places or blocks orders.
 */
export const fundRiskLimits = {
  // Single position as % of fund NAV
  maxPositionPct: 15,        // warning
  hardPositionPct: 25,       // critical

  // Per-position drawdown from entry (%) before an alert fires
  maxDrawdownAlertPct: 20,

  // How far a sleeve may drift above its budget (% of NAV, absolute) before flagging
  sleeveBudgetTolerancePct: 5,
};

export default riskLimits;
