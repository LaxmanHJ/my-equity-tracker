# Retired engine — 2026-12-14

On 2026-12-14 the directional trading engine was removed from the codebase: the factor scores, The Sicilian verdicts, the ML models, the strategies and backtester, signal quality, index analysis, the sentiment pipeline, and the signal queue / live-trading path. The data layer, the dashboard, the fund book, the risk checks and CATALAN stay.

Every removed file is in git history. The last commit with all of it is `c14964b` (branch `move-signal`). To restore one: `git checkout c14964b -- <path>`.

## Why

The user asked to delete processes that don't work or can't reach the goal (profitable trades from ₹1,00,000) and to build a personal "which stocks may move" watchlist instead. The evidence, in order of weight:

1. **No edge on honest data.** On the survivorship-free (point-in-time) universe, the linear composite's 20-day IC fell from +0.040 to +0.003, and the top-BUY hit rate from 58.1% to 33.9%. No track passed the DSR > 0.95 and PBO < 0.15 gate, and the meta-labeler's uplift was about zero ([ml_audit_2026_05_21.md](ml_audit_2026_05_21.md)).
2. **The ML model scored below the always-SELL baseline.** The Random Forest trained 2026-05-30 had a cross-validated accuracy of 38.8% (best fold 41.8%), while SELL was 43.1% of labels.
3. **Real signals died on costs.** Short-term reversal was real (t = 6.3) but did not survive costs ([short_horizon_reversal.md](short_horizon_reversal.md)). The R2 NIFTY500 long-short signal had a gross Sharpe of 1.41 (DSR 0.978) but −0.89 net at 71.6% daily turnover.
4. **Live and backtest were three different engines.**

   | Engine | Inputs | Cutoff | ML role |
   |---|---|---|---|
   | `/api/scores` (`scoring/composite.py`) | 8 factors, IC-weighted | ±40 | Live gates required RF P(BUY) ≥ 40% and meta-labeler ≥ 0.75 |
   | `/api/sicilian` (`sicilian/engine.py`) | 16 sub-scores | ±0.35 | RF was the verdict |
   | Backtest (`strategies/sicilian_strategy.py`) | RF, or 7-factor linear | ±0.40 | RF predicted its own training data |

   The rule that would have traded live (composite + ML gate + meta gate + sentiment + circuit breaker) was never backtested as a whole.
5. **Bugs that made results unreliable** (code review, 2026-12-13):
   - **RSI sign flip.** `sicilian/engine.py` scored RSI contrarian, `(50 − rsi)/30`, while training used trend-following, `(rsi − 50)/30`. RSI was the RF's #2 feature, so the dashboard card fed the model the opposite sign.
   - **In-sample ML backtest.** The final model was fit on all history and then "backtested" on the same days.
   - **Look-ahead in the linear backtest.** It used today's IC weights on past dates.
   - **No exits or sizing in live trading.** The queue enqueued only BUYs, with no position size, and was never connected to a broker.
   - **A backtester that couldn't answer the capital question.** It ran one stock at a time with ₹10k default capital, 30 bp costs, no tax, and a survivors-only universe.
6. **Capital.** At ₹1,00,000, costs and tax make any small edge negative:
   - A ₹10k trade costs about 0.45–0.6% round trip (STT 0.1% each side, stamp duty, a ₹15 DP charge per sell, spread).
   - Short-term gains are taxed at 20%, while index funds held over a year pay nothing below the ₹1.25 lakh LTCG exemption.

## What was removed

**Python (`quant_engine/`)**
- Packages: `ml/` (trainer, predictor, features, labels, meta-labeler, CPCV, diagnostics, the 43 MB `models/sicilian_rf.pkl`), `scoring/`, `sicilian/`, `strategies/`, `backtest/`, `factors/`, `research/` (every closed study), `sentiment/`.
- Routers: `scores`, `index_analysis`, `backtest`, `sicilian`, `ml`, `signal_quality`, `sentiment`. The VIX and FII/DII syncs moved unchanged to `routers/data_sync.py`.
- Data modules that only fed the removed models: `intraday_features.py`, `fundamentals_loader.py`, `market_regime_loader.py`, `sector_indices_loader.py`, `delivery_loader.py`, `news_sentiment.py`.
- 15 test files, root `backfill_signals.py`, and the requirements `scipy`, `SQLAlchemy`, `textblob`, `newsapi-python`, `scikit-learn`, `joblib` and `anthropic`.

**Node (`src/`)**
- Services: `signalQueueService.js`, `convictionGates.js`, `claudeEvaluator.js`, the unused `rapidApiService.js`, and `risk/positionSizing.js`.
- Routes: `/sicilian*`, `/ic-weights`, `/quant/*`, `/signal-quality*`, `/ml/diagnostic`, `/index-analysis`, `/sync/indexes`, `/analysis/signals`, `/reports/daily`, `/fundamentals/:symbol/news`, `/risk/position-sizes`, `/signal-queue/*`.
- Database helpers for signals, the queue, daily reports and news. The sentiment step was removed from the EOD sync.
- `riskLimits` lost `position`, `execution`, `conviction` and `paperTrading`.
- The fundamentals sync no longer writes `stock_news`, whose feed has been stale since May 2024.
- The `@anthropic-ai/sdk` dependency.

**UI (`public/`)**
- Pages: `backtest.html` and `js/backtest.js`, `kb.html`.
- Dashboard sections: Quant Signals, Index Analysis, Signal Quality.
- From the Analysis view: the Sicilian card and the Recent News card.
- `risk.html` was rewritten from "Trade Triggers" to a read-only Risk Monitor.

**Docs**
- `docs/signal_quality.md`, `docs/signal_journal_schema.md`, and the screenshots of the removed pages.

## What stayed

- **Data layer:** `quant_engine/data/*`; `routers/data_sync.py` (`/api/sync/eod`, `/api/sync/vix`, `/api/sync/fii`, `/api/data/freshness`); Angel One services; `stockData.js`; the intraday sync; the option chain / IV snapshot; the EOD sync orchestrator; the price-gap backfills.
- **Dashboard:** holdings, per-stock technicals and risk, fundamentals, analyst and shareholding cards, bulk deals, sector momentum, correlation, alerts, market movers, the MarketAux news feed.
- **Fund book and VRP paper book:** both parked at ₹0, by the user's choice.
- **Risk checks:** stop-loss, daily drawdown, sector concentration.
- **CATALAN.**
- **Research record:** every concept page in this wiki, and the result files in `data/*.json`.

**Known leftover references.** CATALAN's v1 baseline stubs in `catalan/scoring/baselines.py` name `quant_engine/sentiment/scorer.py`. They raise `NotImplementedError`, and v2's pre-registration does not run them, so nothing breaks. If a later CATALAN version needs the TextBlob or FinBERT baselines, restore the scorer from `c14964b`. A few code comments still cite removed files as provenance.

## Turso tables left in place

No table was dropped. These are now inert, and dropping them is a separate decision:

| Table | Rows | Last date |
|---|---|---|
| `signal_queue` | 35 | 2026-04-21 |
| `signals_log` | 35,767 | 2026-07-31 |
| `daily_reports` | 0 | — |
| `stock_news` | 521 | 2024-05-21 |
| `sentiment_daily` | 675 | 2026-12-12 |

## Next

The move-signal build: a morning watchlist of stocks likely to make a larger-than-usual move, with plain reasons. It is an attention list, never a buy or sell call, and it has a forward scorecard. The pre-registered thresholds will live in `move_signal.md` before any results are looked at.
