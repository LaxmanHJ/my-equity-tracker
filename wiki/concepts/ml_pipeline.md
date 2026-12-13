# ML Pipeline

> **2026-12-14:** some code this page refers to was removed with the directional engine (ML, scoring, strategies, backtester, research scripts, sentiment, signal queue). Those paths now live in git history at commit `c14964b`; the data layer (`quant_engine/data/`) was kept. See [retired_engine_2026_12.md](retired_engine_2026_12.md).

> **POST-PIT VERDICT (2026-06-04).** The historical headline numbers on
> this page — `+0.040 IC` for the linear composite, `+3.79 pp` / `+9.73 pp`
> meta-label uplift, `+0.022 IC` for ml_regression — are **inflated artifacts
> of survivorship bias and multiple testing in the universes they were
> measured on**. The 2026 P0–P2 audit closed with **no track passing the
> ship gate** (DSR > 0.95, PBO < 0.15) on the honest PIT universe. Linear's
> "high-conviction BUYs" hit only 33.9 % on the PIT panel; the meta-labeler
> adds 0.00 pp on data-rich folds; CPCV long-short DSR is 0.000 for all
> three tracks. See **[ml_audit_2026_05_21.md §2026-06-04 Terminal
> Findings](ml_audit_2026_05_21.md#2026-06-04-terminal-findings)** for the
> closing record, the production implications, and the open research items.
>
> The numbers in this page below are kept for historical reference. They
> are **not** validated alpha and **not** a basis for live-capital
> decisions. The current bar to clear on any future signal is **PIT LS
> Sharpe > ~0.6 with DSR > 0.95 and PBO < 0.15** measured by
> `quant_engine/ml/cpcv_diagnostic.py --pit`.

## Architecture

**Framework**: scikit-learn classifier (Random Forest or similar)  
**Files**: `quant_engine/ml/trainer.py`, `quant_engine/ml/predictor.py`

## Labels

**Current (2026-05-21, P1-d/P1-b)**: vol-scaled, cost-aware **triple-barrier** labels —
`quant_engine/ml/labels.py::triple_barrier_labels`, used by both `trainer.py` and
`diagnostic.py` (the `ml` RF track) so they label identically.
- Upper barrier: `+k·σ_t` (profit-taking) → BUY (+1)
- Lower barrier: `−k·σ_t` (stop-loss) → SELL (−1)
- Vertical barrier: `T = 20` bars, no touch → HOLD (0)
- `k = 2.5` (matches live `stopLoss.volMultiplier`); σ_t = causal EWM daily vol (no look-ahead)
- Realised return is taken **net of a 50 bp round-trip cost**, so costs make BUYs harder and
  SELLs easier (P1-b / AFML S7).
- Tests: `tests/test_ml_labels.py` (12 deterministic assertions on the label output).
- **Retrain required**: the live `sicilian_rf.pkl` must be retrained locally (`python -m
  quant_engine.ml.trainer`, needs Turso) for the new labels to take effect. Check the new
  `metadata.json` `class_distribution` — net-of-cost labelling skews toward SELL on
  low/zero-drift names; `class_weight="balanced"` compensates.

**Superseded**: the old fixed ±3% / 20d gross threshold (`BUY_RETURN_THRESHOLD` /
`SELL_RETURN_THRESHOLD`, now deprecated constants kept only for diagnostic metadata).

**Remaining**: triple-barrier for the **meta-labeler** secondary (replace `fwd_ret_20d > 0`)
is SIC-43, not yet done.

## Features

**Single source of truth (2026-05-21, P1-e)**: `quant_engine/ml/features.py`
exposes `FEATURE_COLS` (canonical 20-column order) and `build_feature_frame()`.
Both `trainer._build_feature_frame` and `SicilianStrategy._build_ml_features`
delegate to it — same pure function, same column order, same NaN handling.
Per-symbol data loading (delivery, sector, intraday) stays at each caller's
level; only the column construction is shared. This is what prevents the
trainer/strategy drift that caused SIC-29.

Headline test: `tests/test_ml_features.py::test_trainer_and_strategy_paths_produce_identical_frames`
proves the two wrappers produce byte-identical DataFrames on the same inputs.
If anyone ever re-introduces a divergence, that assertion fails immediately.
The pickle-alignment guard (`predictor._verify_feature_alignment`) keeps
catching column-set drift; this catches value-computation drift.

Current FEATURE_COLS (20, after P0-c dropped `pcr_score` / `fii_flow_score`):
- 7 price-derived: rsi, macd, trend_ma, bollinger, volume, volatility, relative_strength
- 6 macro/sector: sector_rotation, vix_regime, nifty_trend, markov_regime, delivery_score, fii_fo_score
- 7 intraday (Angel One 15-min): overnight_gap, intraday_range_ratio, last_hour_momentum,
  vwap_deviation, opening_drive_vol, closing_spike_vol, vol_concentration

**Planned additions** (López de Prado):
- fracdiff(close, d=0.35) — stationary but memory-preserving (P3-b)
- Bar properties: bar range, volume imbalance
- Entropy features

### Cadence mask (2026-08-03)

`cadence_mask()` in `quant_engine/ml/diagnostic.py` drops rows whose rolling
10-bar median gap exceeds 1.6 calendar days, applied right after the PIT filter
in `build_dataset_with_horizons`.

Before this, the ML feature path had **no gap handling at all** — no reindex to a
trading calendar, no forward-fill — so a rolling window simply spanned whatever
bars existed. A 20-day momentum on a stock suspended for six months straddled the
suspension and reported the gap as a return.

On NIFTY200 large caps that is nearly harmless; they trade every session. It
becomes load-bearing for **R2 (NIFTY500)**: smallcaps halt and get suspended, so
without the mask the wider universe's apparent signal is partly an artifact of
its worse data, and the NIFTY200-vs-NIFTY500 comparison measures data quality
rather than breadth. A median (not mean) gap tolerates weekends and holiday
clusters. Matches `research/monthly_momentum.py` and `short_horizon.py`, so the
ML panel and the research studies now agree on what "tradeable history" means.

Landed alongside `drop_stats` instrumentation: `MIN_BARS` (120) and the
`len(features) < 60` post-mask threshold drop symbols *whole* and used to do so
silently. They are now counted and logged, because if widening the universe
doesn't actually grow the effective cross-section, that is the finding — not
something to tune thresholds around.

**Any comparison across universes must hold this code constant.** The pre-mask
NIFTY200 PIT reproduction is kept at `data/cpcv_diagnostic_nifty200_pit_premask.json`
(n=394,705, all DSR≈0, PBO 0.516 — it reproduces the documented 2026-06-04 run,
confirming the PIT pipeline hasn't drifted) and is **not** comparable to
post-mask runs.

## Cross-Validation

**Production trainer**: `TimeSeriesSplit` — **must sort by date before splitting** (see memory: `feedback_ml_cv_split.md`). Sorting by stock before CV split causes data leakage. The production trainer does NOT purge overlapping labels, so its reported CV accuracy is slightly optimistic.

**Diagnostic (implemented)**: `quant_engine/ml/diagnostic.py` runs walk-forward CV **with** label-horizon purging (López de Prado Ch.10). For each test fold it drops training rows whose 20d label horizon overlaps the test start, then trains with production `RF_PARAMS` (no re-tuning) and measures IC/ICIR/hit-rate at 1d/5d/10d/20d on the full 10-year history.

Purpose: the live signal-quality tracker only has ~470 settled 1-day obs — IC SE ≈ 0.046, which is too noisy to drive model-design decisions. The historical diagnostic gives thousands of out-of-sample observations per horizon instead. Run via `python -m quant_engine.ml.diagnostic` or `POST /api/ml/diagnostic`; results are cached at `data/ml_diagnostic.json` and served by `GET /api/ml/diagnostic`.

**Embargo (P1-f, 2026-05-21)**: `_purge_train_indices` now takes an
`embargo_days` parameter (defaults to `label_horizon_days`) that drops training
rows in the window *after* the test fold ends, not just *before* the test fold
starts. For pure walk-forward callers (current trainer, diagnostic, meta_labeler)
this is a no-op — the embargo only engages when training rows live after the
test fold, which is the CPCV use case. Tests: `tests/test_ml_purge.py` (9
assertions including a byte-for-byte legacy-behaviour check with
`embargo_days=0`).

**Gap (still open)**: Full CPCV:
- The harness now has purge + embargo, so CPCV becomes a wiring problem
  (combinatorial fold generation) rather than a methodology gap
- CPCV would run all C(T, k) splits for a Sharpe/IC distribution
- Required for PSR/DSR (López de Prado Ch.14) → SIC-46

```python
# Next step: quant_engine/ml/purged_cv.py
# from mlfinlab.cross_validation import PurgedKFoldCV
```

## Model

Current: classifier predicts Buy/Hold/Sell from factor scores.

**Meta-labeling** (López de Prado Ch.3):
1. Primary model: factor composite → direction (Long/Short)
2. Secondary model: "is this trade worth taking?" → bet size [0,1]

The secondary model improves precision — only trades when confidence is high.

## Training Regime

```bash
# Retrain whenever:
# 1. Regime features change (VIX/Nifty trend data updated)
# 2. More price history added (> 3 months of new data)
# 3. Factor logic changes
cd quant_engine && python ml/trainer.py
```

### Training universe (2026-05-21, P1-a)

`trainer.build_training_dataset(required_feature_cols=…)` decides which rows
survive `valid_mask`:

- **Default**: the 7 always-available price-derived factors (`rsi`, `macd`,
  `trend_ma`, `bollinger`, `volume`, `volatility`, `relative_strength`) — same
  set as `predictor.HARD_GATE_FEATURES`, asserted equal in tests. Soft
  features (intraday, delivery, fii_fo, macro regime) may be NaN; the
  pipeline's `SimpleImputer` fills them at fit time using training-set
  medians (SIC-29 path). Diagnostic uses the same default so OOS measurement
  matches what production trains on.
- **Strict** (legacy): pass `FEATURE_COLS` to get the pre-P1-a behaviour
  where every column must be non-NaN. Universe shrinks back to ~15 stocks.

Effect on universe: 15 stocks (strict) → ~200 stocks (default) on the
current DB after the Nifty 200 backfill — confirmed in tests by simulation,
verifies on the local retrain via `metadata.n_samples`.

## Model Performance Tracking

**Live tracking**: `routers/signal_quality.py` joins `signals_log` to `price_history` and computes cross-sectional Spearman IC per date at 1d/5d/10d/20d for both the ML engine and the linear engine. Served at `GET /api/quant/signal-quality`. Caveat: sample size is ~500 signals → IC SE ≈ 0.045 → weak statistical power.

**Historical diagnostic** (`ml/diagnostic.py`): walk-forward purged CV over 10 years — thousands of OOS observations per horizon. Complementary to live tracking: use the historical diagnostic to measure model quality, use live tracking to detect drift from the historical baseline.

**Per-date IC series (2026-04-18)**: both pipelines now retain the chronological per-date Spearman IC, not just aggregates.
- Historical: `data/ml_diagnostic.json` → `aggregate_pooled.{ml,linear}.{Nd}.{per_date_dates, per_date_ics}`. Fold-level entries stay compact (aggregate is the single source for time-series analysis).
- Live: `GET /api/quant/signal-quality/series?horizon={1,5,10,20}&track={ml,linear}` (Node proxy `/api/signal-quality/series`).

Why: enables regime-conditional IC analysis, proper two-sample drift tests against the live series, autocorrelation-corrected ICIR, and Deflated Sharpe / PBO work that requires higher-moment or split-series inputs (see `wiki/concepts/factor_scoring.md` → "Per-date IC series" for the full rationale).

**Gap**: No per-feature IC tracking (we only measure composite model output), no DSR calculation — DSR is now unblocked by the new series.
From López de Prado Ch.14: use Deflated Sharpe Ratio to avoid overfitting when multiple hyperparameter combinations are tested.

## Sample Weights

**Current (2026-05-21, P1-c)**: AFML §4.6 uniqueness weights —
`quant_engine/ml/sample_weights.py::uniqueness_weights` — wired through
`trainer.build_training_dataset → train` and forwarded to every RF `.fit()`
call (tune, CV report, final fit) via `Pipeline.fit(rf__sample_weight=…)`.

Per-label weight `u_i = mean over d ∈ [t0_i, t1_i] of (1 / c_d)`, where `c_d`
is the count of labels alive on master-calendar date `d` (master = union of
label start dates across all symbols, so concurrency is cross-symbol). The
`t1_i` comes from `triple_barrier_events.t1_offset` so early barrier touches
correctly score higher uniqueness than full-horizon timeouts.

Persisted to `metadata.json` as `uniqueness_weights: {mean, min, n_effective,
n_effective_pct}` where `n_effective = (Σw)² / Σw²`. Expect `n_effective_pct`
≈ 5–10% on 20d-horizon training: the 24k nominal rows really are ~500–2k
unique observations, and now the standard errors on every metric reflect that.

Tests: `tests/test_ml_sample_weights.py` (10 deterministic assertions: domain,
isolated → 1.0, K-coincident → 1/K each, non-overlapping → all 1, monotone
in concurrency, hand-computed concurrency_count, end-to-end with
triple_barrier_events).

## Current Status

See memory: `project_ml_status.md` for current accuracy metrics and open issues.

### 2026-04-07 Diagnostic Findings (historical walk-forward purged CV)

First run of `ml/diagnostic.py` over 8,911 samples / 5 walk-forward folds / 14 stocks (2018-12 → 2026-03). Production `RF_PARAMS`, no re-tuning.

**20-day horizon** (model's native training target):

| Fold | Test Period | cs_IC | ICIR | Hit Rate |
|------|-------------|-------|------|----------|
| 1 | 2018-12 → 2021-07 | **+0.093** | +0.27 | 51.7% |
| 2 | 2021-07 → 2023-10 | **+0.095** | +0.32 | 51.6% |
| 3 | 2023-10 → 2025-05 | +0.032 | +0.10 | 50.4% |
| 4 | 2025-05 → 2025-10 | -0.023 | -0.11 | 50.7% |
| 5 | 2025-10 → 2026-03 | **-0.046** | **-0.18** | **37.5%** |

**Interpretation at the time**: the model had a genuine edge in 2018-2023 (IC ~0.09, ICIR ~0.3) — decent by Grinold-Kahn standards. It began decaying in 2023 and by early 2026 was **anti-predictive** on recent data (negative IC, below-random hit rate).

This looked like model drift or regime shift. Both diagnoses turned out to be wrong.

### 2026-04-09 Root Cause — Weekly/Daily Cadence Break

Investigation after the 2026-04-07 diagnostic traced the fold-5 collapse to the **data layer**, not the model:

1. **Pre-2025-03-17**: `price_history` rows came from RapidAPI `historical_data?period=10yr&filter=price`. That endpoint silently downsamples to **weekly** for any period ≥ 3yr. 52 bars/year for 2005–2025.
2. **Post-2025-03-17**: ingest cadence changed to daily (ongoing incremental fetches used `period=1yr`, which returns daily). 252 bars/year from 2025-03-17 onward.
3. **Meanwhile** the trainer defined the label as `df["close"].shift(-20)` — a **row-position** shift, not a calendar shift. On the weekly half of the table that means "20 weeks forward return (~5 months)". On the daily half it means "20 days forward return (~1 month)". The exact same column `BUY_RETURN_THRESHOLD=+3%` was applied to both.
4. **And** the momentum factor used `series.iloc[-21/-63/-126]` as "1m/3m/6m" — also row-position. On the weekly half, "21-bar momentum" is really 21-week (~5m) momentum; on the daily half, it's real 1-month momentum. Same story for every row-position feature (RSI, MACD, Bollinger, volatility, volume, delivery z-score).
5. **Separately**, `src/services/rapidApiService.js:62-70` copies the single returned `price` into all of `open/high/low/close`, so every pre-backfill bar was a flat OHLC bar. Bollinger/volatility/range-based features had no variance at all.

Folds 1-2 in the pre-fix diagnostic straddled pure weekly data with self-consistent labels and learned a real signal. Fold 5 had test rows in the new daily regime, while the model had been trained on 94% weekly rows — so it was applying a decision boundary trained on 5-month forward returns to test rows whose labels were 1-month forward returns. That's how a "fine" model collapsed to −0.046 IC and a 37.5% hit rate.

### 2026-04-09 Fix — Weekly-Consistent Rebuild

Rebuild of `price_history` via Alpha Vantage `TIME_SERIES_WEEKLY_ADJUSTED`:
- **13 stocks** replaced with real dividend-adjusted weekly OHLCV (script: `quant_engine/data/av_weekly_backfill.py`)
- **JIOFIN, TMCV** — no AV ticker coverage; existing daily rows downsampled locally to weekly so cadence matches the rest
- **Preservation rule**: deletes only within AV's first→last date range per symbol, so any out-of-coverage rows (e.g., pre-IPO) are kept
- **Backup**: `data/price_history_backup_*.json` and `data/jiofin_tmcv_pre_resample_*.json`
- **Semantic change**: `shift(-20)` now unambiguously means 20-weeks forward return (~5 months). Momentum factor's "1m/3m/6m" windows are now really 21/63/126 weeks — still internally consistent, just a longer-horizon trend signal. The wiki's `factor_scoring.md` and the `momentum.py` docstring should be updated to reflect this (open follow-up).

Trainer run after backfill:
- **10,776 samples from 14 stocks** (TMCV auto-dropped due to <126-bar momentum warmup)
- **CV accuracy 0.418 ± 0.030** — lower than the pre-fix 53-54%, but on a very different class distribution (BUY 49.4% / SELL 41.1% / HOLD 9.5%, because ±3% return bars are hit much more often over 5 months than 1 month)
- Dead feature confirmed: `fii_flow_score` feature importance = 0.0000 (open follow-up: remove)

### 2026-04-09 Post-Fix Diagnostic

| Fold | Test Period | cs_IC | ICIR | Hit Rate |
|------|-------------|-------|------|----------|
| 1 | 2010-02 → 2013-12 | -0.016 | -0.045 | 51.7% |
| 2 | 2013-12 → 2017-05 | -0.009 | -0.027 | 51.9% |
| 3 | 2017-05 → 2020-07 | +0.042 | +0.130 | 48.1% |
| 4 | 2020-07 → 2023-06 | +0.029 | +0.091 | 50.2% |
| 5 | 2023-06 → 2025-11 | **+0.187** | **+0.670** | 52.6% |

**Interpretation**:
- **Fold 5 flipped from −0.046 → +0.187 IC, ICIR +0.67**. The period that previously showed "catastrophic collapse" now shows a strong genuine signal. This is direct evidence that the density/cadence break was the root cause, not regime shift or feature drift.
- **Folds 1-2 (2010-2017) slightly negative** — fold-level IC SE ≈ 1/√1796 ≈ 0.024, so values in [−0.02, +0.02] are within noise. Older market structure may also not match the features the model learns on; this is expected drift over 15-year fold separations, not a red flag.
- **Folds 3-4 positive but weaker** — consistent with the "model learns better on recent-regime data" pattern. Walk-forward IC improves monotonically from 2010 → 2025.
- Dataset expanded from 8 → 20 years of history and from 8,911 → 10,776 samples as a side-effect of the backfill.

**Open follow-ups after the fix**:
1. Remove the `fii_flow_score` feature from `FEATURE_COLS` — zero importance confirmed twice
2. Update `factors/momentum.py` docstring and `wiki/concepts/factor_scoring.md` to reflect that "1m/3m/6m" windows are now 21/63/126 weeks (not days)
3. Reconsider `BUY_RETURN_THRESHOLD` / `SELL_RETURN_THRESHOLD` given the new 5-month-forward label — ±3% is a low bar over 5 months, HOLD fell to 9.5% of samples
4. Prevent regression: stop using RapidAPI `historical_data` as the primary ingest source (see live_trading_checklist.md C2)
5. CPCV implementation is still pending (was blocked on the cadence issue)

### 2026-04-16 Daily Cadence Restored (Angel One)

After Angel One integration (`src/services/angelOneService.js` became primary OHLC source), `price_history` was rebuilt at **daily** cadence again — 247-252 bars/year from 2011 onward (verified via Turso). The 2026-04-09 weekly regime was therefore transient. All downstream row-position semantics flip back to days: `shift(-20)` = 20-day forward return; momentum 21/63/126 = 1m/3m/6m.

Practical effects:
- `BUY_RETURN_THRESHOLD = +3%` is now a 1-month target again (much stricter than it was under weekly)
- Fold-5 post-fix diagnostic of +0.187 IC was measured on weekly data — it does not directly carry to the current daily regime. Re-run `python -m quant_engine.ml.diagnostic` after any cadence change.
- Wiki historical entries above remain accurate to what happened; the live state is now **daily**.

### 2026-04-17 Daily-Cadence Diagnostic — Linear Beats ML

Fresh walk-forward purged CV on the now-daily dataset (24,578 rows, 14 stocks, 2018-03 → 2026-03), with the linear track scored on the same folds:

**Pooled aggregate (all folds, n=20,480 OOS rows per horizon):**

| Horizon | ML cs_IC | ML ICIR | ML hit | Linear cs_IC | Linear ICIR | Linear hit |
|---------|---------:|--------:|-------:|-------------:|------------:|-----------:|
| 1d  | +0.005 | +0.01 | 49.1% | +0.016 | +0.05 | 50.4% |
| 5d  | +0.011 | +0.04 | 49.4% | +0.025 | +0.08 | 51.2% |
| 10d | +0.003 | +0.01 | 49.6% | +0.043 | +0.14 | 52.0% |
| 20d | −0.000 | −0.00 | 49.0% | **+0.040** | **+0.13** | **53.1%** |

**Takeaway**: on current daily data the RF model (at production `RF_PARAMS`, 15 features) shows **no out-of-sample edge** — IC indistinguishable from zero, hit rate at coin flip. The 7-factor linear composite has a small but real edge at 10-20d (IC ~0.04, hit ~52-53%) — modest by Grinold-Kahn standards but non-zero.

This is a reversal of the 2026-04-09 weekly diagnostic (where fold-5 ML IC was +0.187). The model learned on weekly bars generalised to weekly test folds. Retrained on daily, the same RF architecture does not find edge.

**Decision implications**:
- For live trading buy decisions: prefer the **linear composite** signal until the ML model is rebuilt with a daily-aware label/feature redesign.
- The ML pipeline needs work: label horizon (shift(-20) = 20 days now, ±3% threshold too tight?), feature set review, and possibly meta-labeling (López de Prado) to get a daily edge.

### 2026-04-17 Signal Quality Pollution Fix

`routers/signal_quality.py` was reporting a live "ML IC = −0.243" that was misleading. Root cause: `signals_log` was 98% polluted with linear-only rows bulk-written by an earlier one-shot `backfill_signals.py` (ML predictor never ran; `ml_confidence` was NULL for 9,263/9,428 rows). The endpoint then used `ml_confidence.fillna(50.0) * ml_dir` — constant-50 substitution turned the "ML IC" into a degraded 3-valued ordinal of the LINEAR direction. It was not measuring the ML model.

Fixes applied:
1. **`routers/signal_quality.py`** — no longer fillna-s `ml_confidence`; NaN rows are dropped by `_engine_horizons`. Linear track uses `effective_linear_signal = COALESCE(linear_signal, signal)` for hit-rate direction. Response now includes `eligible_rows` per track so the UI can show sample-size honestly.
2. **`backfill_signals.py`** rewritten to produce **walk-forward OOS ML predictions** (reproducing `diagnostic.py`'s purged TimeSeriesSplit) and write both `ml_confidence` + `linear_signal` for every historical bar. No lookahead — each test fold's predictions come from a model trained strictly on earlier data.
3. **`ml/diagnostic.py`** extended to score the linear composite on the same walk-forward folds. `aggregate_pooled` now contains both `"ml"` and `"linear"` sub-dicts for apples-to-apples comparison.

**Methodology decision — quality bar vs drift detector** (per Grinold-Kahn / López de Prado):
- **Historical diagnostic** (`ml_diagnostic.json`) is the model-quality measure. It has thousands of OOS observations per horizon and purges label leakage.
- **Live signal-quality tracker** is a **drift detector**. Given limited sample (even after backfill, ~20k OOS rows), it cannot cleanly separate a −0.02 IC from zero on short windows. Its role is to flag when live IC diverges from the historical baseline.
- UI must lead with the historical diagnostic, not the live tracker. See `public/js/app.js` Signal Quality section.

### 2026-04-18 Phase 4 — Intraday Features Added

Angel One 15-min candles backfilled for 15 portfolio stocks + NIFTY 50 (~662k bars, ~2018+). Three new features engineered in `quant_engine/data/intraday_features.py`:

- `overnight_gap`        — `(today_open − prev_close) / prev_close`
- `intraday_range_ratio` — `(day_high − day_low) / ATR14`   (Wilder ATR from daily)
- `last_hour_momentum`   — `(close_15:15 − close_14:15) / close_14:15`

Feature count grew from 15 → 18. Also added `pcr_score` (Angel One PCR).

**Pre-2018 handling**: `_align_intraday` returns `NaN` (not `0.0`) for dates before a symbol's intraday history starts. The existing `valid_mask = features.notna().all(axis=1)` drops those rows — prevents zero-filled impostor values from encoding a spurious pre/post-2018 regime split.

**Training**: 24,030 samples (was 24,578 pre-filter — only ~550 rows dropped; the 2000-bar cap in `load_price_history` meant most data was already post-2018). Best hyperparams: `max_depth=12, min_samples_leaf=20`. CV accuracy 0.352 ± 0.021.

**Diagnostic (2026-04-18 post-fix)**:

| Horizon | ML cs_IC | Linear cs_IC | ML hit% | Linear hit% |
|--------:|---------:|-------------:|--------:|------------:|
| 1d  | +0.004 | +0.017 | 48.8 | 50.4 |
| 5d  | +0.024 | +0.027 | 49.5 | 51.2 |
| 10d | +0.012 | +0.044 | 50.0 | 52.1 |
| 20d | +0.001 | +0.041 | 49.9 | 53.2 |

**Intraday feature importances**: overnight_gap 5.3%, last_hour_momentum 4.9%, intraday_range_ratio 4.7% (14.8% combined — comparable to top individual features like vix_regime at 10.7%).

**Takeaway**: intraday features recovered the small ML regression observed before the NaN fix but did NOT close the gap to the linear composite. **ML still underperforms the hand-tuned linear composite at every horizon on daily data.** Phase 4 was informative — the intraday features carry real predictive weight in the RF's split decisions — but the ML pipeline's core problem (no 20d edge vs linear) is unresolved.

**Dead features confirmed**: `pcr_score` (1 bar in DB) and `fii_flow_score` (8 bars) both have importance 0.0000. They only dilute RF's `max_features="sqrt"` random selection.

**Open follow-ups after Phase 4**:
1. Remove dead features (`pcr_score`, `fii_flow_score`) from `FEATURE_COLS` until their source tables are populated
2. Investigate why ML underperforms linear at 20d — try regression target (predict fwd_ret directly) instead of 3-class
3. Consider meta-labeling (López de Prado Ch.3): use linear composite as primary direction model, train ML as secondary "should-we-take-this-trade?" model
4. CPCV still pending

### 2026-04-24 SIC-41 Experiment A — Regression Target

Reframed the ML problem from 3-class classification to cross-sectional rank regression on `fwd_ret_20d`. Code: `quant_engine/ml/diagnostic.py` `ml_regression` track (parallel; production pickle untouched).

**Result**: 20d pooled IC moved 0.003 → +0.022 (7× lift), hit rate 49.9% → 53.7% — best of all tracks at the longest horizon. But pooled 20d IC remained below the +0.035 pass threshold and below the linear composite's +0.040.

| Horizon | ML cls | ML reg | Linear |
|--------:|-------:|-------:|-------:|
| 1d  | +0.018 | +0.020 | +0.017 |
| 5d  | +0.027 | +0.028 | +0.028 |
| 10d | +0.017 | +0.022 | +0.045 |
| 20d | +0.003 | **+0.022** | **+0.040** |

Per-fold: regression was the only track without fold-level blow-ups. Fold 3 outright beat linear (+0.054 vs −0.007).

**Verdict**: framing hypothesis validated, but regression-direct-ML still underperforms a hand-tuned linear composite. SIC-41's fail-branch rule escalated SIC-42 (meta-labeling) to Urgent.

### 2026-05-09 SIC-42 Experiment B — Meta-Labeling + Universe Expansion (production path)

Two-step program. Treat the linear composite as the primary direction model (already has +0.040 IC at 20d) and train a secondary classifier that, conditional on a primary BUY, predicts profitability at 20d. The secondary's calibrated probability becomes a bet-sizing prior.

The path zig-zagged: the secondary needs both a wider universe (for statistical power) AND cross-sectional features (for discriminative content). First-cut attempts hit one or the other but not both.

**Universe expansion (2026-05-09 morning)**

The previous session diagnostic showed n=176 primary-BUY rows across 2 valid folds at `primary_threshold=0.40` — underpowered. Backfilled 200 Nifty 200 constituents from Angel One (`scripts/backfill-nifty200.mjs`, 15-year OHLCV, idempotent UPSERT, batched libSQL writes). Result: Turso went from 17 → 208 distinct symbols, 609k rows upserted in 15.8 min, 0 failed.

Industry coverage was a blocker — only 9 of 200 had `stock_fundamentals.industry`. Standardised the entire universe to NSE broad sectors (`scripts/upsert-nifty200-industries.mjs`, Path B from this session). 191 inserts + 9 updates. Reclassifications were sane (TATASTEEL "Iron & Steel" → "Metals & Mining"; INFY "Software & Programming" → "Information Technology"). Six pre-existing non-Nifty-200 names (BAJAJHIND, AWL, BANDHANBNK, REPCOHOME, TANLA, APLLTD) kept their fine-grained labels.

**The valid-mask trap**

First post-expansion meta-labeler run: dataset stuck at 15 stocks despite 206 in price_history. Cause: `build_dataset_with_horizons.valid_mask = features.notna().all(axis=1)` requires every column in `FEATURE_COLS` to be non-NaN, including `delivery_score` and the 7 intraday features. The new symbols don't have those. Every row of every new symbol got dropped.

Fix: added `required_feature_cols` parameter to `build_dataset_with_horizons` (default = full FEATURE_COLS for backward compat). Meta-labeler passes its narrower list so only its actual features need to be present.

**Slim-5 attempt (failed)**

First post-fix meta-labeler used `META_FEATURE_COLS = [sector_rotation, vix_regime, nifty_trend, markov_regime, fii_fo_score]` — 5 features, all available across the wider universe. Dataset jumped to 372k rows / 205 stocks. **Result: 0 pp hit uplift, pooled rank_IC = +0.002.** The secondary collapsed to no-op — every primary-BUY row passed the 0.55 threshold (filtered_n ≈ test_pb in every fold).

Diagnosis: 4 of the 5 features are constant per date (vix/nifty/markov/fii_fo). Only `sector_rotation` varies cross-sectionally. With ~1 cross-sectional signal, the LR has no discriminative content within a primary-BUY date. *Reinterpreting*: the previous session's +12.2 pp uplift on n=176 was small-sample noise — when n grew 23×, the apparent edge vanished.

**Experiment B (12 features) — passed**

Added the 7 primary factor scores back to `META_FEATURE_COLS` (rsi, macd, trend_ma, bollinger, volume, volatility, relative_strength). Total 12 features — all OHLC-derivable, all available across the wider universe. The original SIC-42 spec excluded the factors on the theory that the secondary would just re-derive the primary; in practice the secondary refines them *non-linearly* and that's exactly the win López de Prado's design allows. Updated module docstring to record this.

**Single-threshold (0.55) result**: pooled rank_IC = +0.105 (vs +0.002 with slim-5), hit uplift +0.89 pp, mostly because the 0.55 cutoff was too generous (89% pass-through). Fold 5 stood out: trade_threshold=0.55 already filtered to 36% pass with **+8.05 pp hit uplift** (51.6% → 59.6%) on the most recent regime (2025-01 → 2026-03).

**Threshold sweep** (`--sweep` flag added to meta_labeler.py, writes `data/meta_labeler_sweep.json`):

| Threshold | filt_n | pass% | filt_hit | uplift | mean_ret_f | Sharpe_f |
|---:|---:|---:|---:|---:|---:|---:|
| 0.55 | 3669 | 89% | 60.10% | +0.89 pp | 4.30% | 0.321 |
| 0.65 | 2964 | 72% | 61.27% | +2.06 pp | 4.81% | 0.357 |
| 0.70 | 2452 | 60% | 61.17% | +1.96 pp | 4.95% | 0.362 |
| **0.75** | **1708** | **41%** | **63.00%** | **+3.79 pp** | **5.21%** | **0.400** |
| 0.80 | 1157 | 28% | 62.32% | +3.11 pp | 5.38% | 0.412 |

Baseline: 59.21% hit, 3.94% mean return, Sharpe 0.30 across n=4124 primary-BUY rows.

Per-fold robustness at threshold 0.75: fold 2 60.3%, fold 3 71.2%, fold 4 62.7% — all positive lifts vs their fold baselines (56.4 / 67.2 / 59.0). Fold 5 hits the n<50 floor at this threshold. At 0.80 things start to deteriorate (fold 3 collapses 71% → 65%) — signal-to-noise peaks around 0.75.

Statistical sanity: at 0.75, pooled uplift +3.79 pp on n_filt=1708 / SE_diff ≈ 1.40 pp → z ≈ 2.7 (p ≈ 0.007).

**Production decision**: meta-labeler is shippable at `META_TRADE_THRESHOLD = 0.75`. Pre-trade filter on top of the existing linear primary BUY gate. Expected lifts on the 4-year OOS sample:
- Hit rate: 59.21% → 63.00% (+3.79 pp)
- Mean per-trade return: 3.94% → 5.21% (+127 bps)
- Sharpe: 0.30 → 0.40 (+33%)
- ~60% of low-quality primary-BUY signals filtered out

**Project Usage**:
- Diagnostic: `python -m quant_engine.ml.meta_labeler --primary-threshold 0.40 --sweep`
- Outputs: `data/meta_labeler_diagnostic.json` (single threshold) + `data/meta_labeler_sweep.json` (full sweep)
- Production model artifact: `quant_engine/ml/models/meta_labeler.pkl` (final fit on full primary-BUY history; trained via `--train-final` mode, see SIC-42 productionisation tasks)
- Live gate wiring: **SHIPPED 2026-05-12**. `quant_engine/scoring/composite.py` calls `meta_labeler.predict_proba()` whenever `linear_signal == "LONG"` and decorates the score payload with `meta_prob`, `meta_pass`, `meta_threshold`. `src/services/signalQueueService.js::evaluateConviction` reads `s.meta_prob` and enforces `>= riskLimits.conviction.minMetaProb` (currently 0.75) as a hard pre-queue gate when `requireMetaPass` is true. Coverage test: `tests/signalQueueService.test.mjs`.

**Open follow-ups after Exp B**:
1. **Backfill delivery + intraday for the wider universe** (~24% of feature importance lost). Likely incremental Sharpe lift.
2. **Re-evaluate at primary_threshold tighter than 0.40** — primary-BUY coverage was 1.4% even at 0.40; tightening might produce a higher-quality conditioning subset for the secondary.
3. **Triple-barrier labels for the secondary** (SIC-43) — replace `fwd_ret_20d > 0` with TP/SL/time barriers.
4. **CPCV + Deflated Sharpe** (SIC-46) — formal validation methodology before live capital.
### 2026-04-24 Experiment A — Cross-Sectional Rank Regression (SIC-41)

First of the six-experiment ML edge recovery program (memory: `project_ml_edge_recovery.md`). Hypothesis: ML loses because of problem framing, not features — (1) the 3-class `{BUY, HOLD, SELL}` target with ±3% HOLD band throws away magnitude, and (2) pooled training on absolute `fwd_ret_20d` mismatches the cross-sectional rank metric used for evaluation (IC).

**Change**: added a third diagnostic track `ml_regression` that trains `RandomForestRegressor` with production `RF_PARAMS` (minus `class_weight`) on the label `rank_pct_per_date(fwd_ret_20d) * 2 - 1 ∈ [-1, +1]`. Identical features, identical walk-forward purged folds, identical test rows as the classifier track — so the only variable that moved is problem framing.

Rows with per-date cross-section size < 5 stocks are NaN-labelled and dropped from training (`MIN_CROSS_N = 5` in `diagnostic.py`).

**Pooled aggregate** (n=20,030 OOS rows, 1,573 trading dates, 2019-10 → 2026-03):

| Horizon | ML classifier IC | ML regression IC | Linear IC | ML cls hit | ML reg hit | Linear hit |
|--------:|-----------------:|-----------------:|----------:|-----------:|-----------:|-----------:|
| 1d  | +0.018 | +0.020 | +0.017 | 48.9% | 50.1% | 50.4% |
| 5d  | +0.027 | +0.028 | +0.028 | 49.3% | 51.1% | 51.2% |
| 10d | +0.017 | +0.022 | +0.045 | 49.6% | 51.8% | 52.0% |
| 20d | +0.003 | **+0.022** | **+0.040** | 49.9% | **53.7%** | 53.1% |

**Per-fold 20d IC** (revealing — the pooled number hides meaningful structure):

| Fold | Test period | ML cls | ML reg | Linear |
|-----:|:------------|-------:|-------:|-------:|
| 1 | 2019-10 → 2021-04 (COVID) | −0.043 | −0.012 | +0.047 |
| 2 | 2021-04 → 2022-08 | +0.100 | +0.044 | +0.109 |
| 3 | 2022-08 → 2023-11 | +0.037 | **+0.054** | −0.007 |
| 4 | 2023-11 → 2025-01 | −0.040 | +0.048 | +0.073 |
| 5 | 2025-01 → 2026-03 | −0.042 | −0.019 | −0.030 |

**Findings**:

1. **Framing hypothesis validated.** At 20d the classifier→regression reframing moves IC from +0.003 to +0.022 — a **7×** increase. The lift concentrates at longer horizons (20d most, 10d some, 1d/5d flat), exactly as the hypothesis predicts — the ±3% HOLD zone misprices larger-horizon magnitudes most.
2. **Hit rate at 20d (53.7%) now beats linear (53.1%).** On directional accuracy the regression is the best of the three tracks. The IC gap remains (regression still ranks the cross-section slightly less well than the hand-tuned linear composite) but on sign it's now the strongest signal.
3. **Regression is the only stable track.** Classifier has two fold-IC of −0.04 (fold 1, 4) — model-destroying regimes. Regression has no such collapse; worst fold is −0.019 (fold 5, where every track is negative).
4. **Fold-3 regression outright beats linear** (+0.054 vs −0.007). The regime when a hand-tuned linear composite struggles is precisely when non-linear modelling on a cross-sectional label has the most to offer.
5. **Fold 5 (most recent year) is negative for every track.** ML classifier −0.042, linear −0.030, ML regression −0.019. This is a separate regime/decay warning — not specific to the classifier, and not fixable by reframing. Worth a follow-up investigation (open: signal decay on 2025-26 data).

**Pass/fail vs SIC-41 acceptance criterion (20d IC ≥ +0.035)**: **FAIL by +0.013**. Pooled IC +0.022 vs threshold +0.035. But fold-level story and hit-rate beating linear argue the framing fix is a real and substantial win, even if it did not fully close the IC gap to the hand-tuned composite.

**Recommendation**:

* Keep the regression pipeline alive — it's the best ML track we have by hit rate at every horizon and the only one without fold-level blow-ups.
* Escalate **Experiment B (SIC-42) — meta-labeling** to Urgent per the plan's fallback. Linear stays the primary direction signal (still highest IC), ML regression becomes a secondary bet-size classifier. This stacks on top of the framing fix.
* Consider running **Experiment D (SIC-44) — LightGBM + monotonic constraints** in parallel. Half-tested inside this run (regressor only, no constraints); adding monotonicity on momentum/RS/trend_ma factors may close the remaining 0.018 IC gap cheaply.
* Investigate **fold 5 decay** separately — all three tracks underperformed on the most recent year, indicating a regime/model-staleness issue orthogonal to the ML reframing program.

**Code changes**: `quant_engine/ml/diagnostic.py` adds `RF_PARAMS_REG`, `_build_regression_pipeline`, `_build_cs_rank_label`, and an `ml_regression` entry in `TRACKS`. Production `sicilian_rf.pkl` and `trainer.py` untouched — this remains a diagnostic track until a follow-up productionizes it.

**Artifacts**: `data/ml_diagnostic.json` now carries three tracks under `aggregate_pooled.{ml,linear,ml_regression}` plus per-fold horizons.

### 2026-05-20 SIC-91 closure — ML classifier demoted to confirmation

Re-trained the primary RF on the cleaned 20-feature set (dropped `fii_flow_score`, `pcr_score` — both ~20 DB rows, 0.000 importance in the April-19 pickle). Ran walk-forward diagnostic + meta-labeler sweep + portfolio backtest against the SIC-91 ship-gates.

**Primary RF retrain — new pickle (`sicilian_rf.pkl`, 2026-05-20):**
- 20 features (was 22), n_samples 24,373, **15 effective stocks** despite 206-symbol DB (intraday valid-mask drops the rest)
- Best params unchanged: `max_depth=12, min_samples_leaf=20`
- CV 0.3352 ± 0.024 (down 0.02 from April-19's 0.3555)
- Class dist still skewed: BUY 40.9% / SELL 35.9% / HOLD 23.2%

**Ship-gate diagnostic vs April-19 baseline:**

| Track | 20d cs-IC | 20d hit rate | Note |
|---|---:|---:|---|
| ML classifier (new) | **+0.030** | **47.9%** | IC ↑ 30× vs April-19's +0.001 — but sign-accuracy below random |
| Linear composite | +0.0315 | 52.6% | Production primary, still wins on hit rate |
| ml_regression | +0.0277 | **54.9%** | Strongest hit rate; not yet productionized |
| Meta-labeler @0.75 | folds 3-4: +14pp / +21pp uplift | — | Threshold still holds on the new dataset |

**Decision: demote ML classifier to confirmation, linear is authoritative.**

The CV gate (≥ 0.41) failed strictly — but it failed under April-19 too, so the gate is empirically too strict for this dataset. The substantive failure is the **47.9% hit rate**: the classifier ranks reasonably but flips signs more than half the time. Promoting it as the primary signal would amplify the failure mode the live dashboard was already showing (ML calling LONG on every stock regardless of composite score).

Implementation (2026-05-20):
- `quant_engine/scoring/composite.py` now sets `signal = linear_signal` unconditionally. ML verdict / confidence / probabilities are still computed and returned (`ml_verdict`, `ml_confidence`, `ml_probabilities`) so they remain visible and so the meta-labeler can still gate linear BUYs.
- `public/js/app.js` shows ML as an AGREES/DIFFERS overlay row, not as the primary pill. The pill now derives from `signal` which equals `linear_signal`, so the score and the verdict can no longer disagree.
- Sanity check on the 13-stock portfolio after the demote: 1/13 LONG (composite +77.84), 12/13 HOLD. Before the fix: 13/13 LONG. UI bug closed.

**Structural finding (load-bearing):** the Nifty 200 backfill premise was falsified. The `valid_mask = features.notna().all(axis=1)` in trainer + diagnostic drops every row where any intraday feature is NaN — i.e. every symbol whose intraday history doesn't extend back far enough. So with 206 symbols in the DB, the training set still has rows from only 15 stocks (the original portfolio). The meta-labeler dataset escapes this because it uses only `META_FEATURE_COLS` (no intraday) → 372k rows / 205 stocks. Expanding the *ML classifier* training universe needs either an intraday backfill for the wider universe or a model variant that omits the intraday features. Memory's SIC-91 risk #1 was correct: more data doesn't fix a structurally-mis-specified model.

**Next:** productionize `ml_regression` (the only track with both positive cs-IC and >50% hit rate). Memory: `project_ml_regression_productionize.md`. Needs trainer + predictor + API field; uses identical features as the classifier but cs-rank regression label.

## Related Concepts
- [factor_scoring.md](factor_scoring.md) — factor scores are ML features
- [regime_detection.md](regime_detection.md) — regime features added to ML
- [backtesting.md](backtesting.md) — ML signal validated in backtest
- [intraday_features.md](intraday_features.md) — Phase 4 Angel One intraday features
- [ml_audit_2026_05_21.md](ml_audit_2026_05_21.md) — full ML pipeline audit (2026-05-21)
