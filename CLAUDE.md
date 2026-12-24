# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Wiki Discipline

The project maintains a research wiki at `wiki/`. **Every implementation must also update the wiki.**

- **Before implementing**: Run `grep -r "topic" wiki/` to find relevant pages. Read them.
- **After implementing**: Update `## Project Usage` section in the relevant paper/concept page.
- **New algorithm from a paper**: Create or update `wiki/papers/<paper>.md`.
- **New concept/technique**: Create or update `wiki/concepts/<concept>.md`.
- **Wiki index**: `wiki/README.md` — add any new pages here.
- **Raw PDFs**: `~/Desktop/Proyectos/Scilian-Books/` — ingest by reading and writing a wiki page.

Wiki operations:
- **Ingest** a paper: Read source PDF → write/update `wiki/papers/<slug>.md` covering: problem, method, key numbers, and `## Project Usage` section.
- **Query** the wiki before implementing anything new: search concept pages first.
- **Update** after any code change: add what was implemented, where, and what gaps remain.

## Commands


### Data management
```bash
npm run fetch          # Backfill historical price data into SQLite

# Backfill India VIX into market_regime table (market context):
python3 -m quant_engine.data.backfill_regime --from-csv ~/Downloads/india_vix.csv
# Download CSV from: nseindia.com → Market Data → Volatility → Historical VIX
```

### Testing
```bash
npm test                                          # Node.js tests
python -m pytest quant_engine/tests/ -q           # Python data-service tests
python -m pytest catalan/tests/ -q                # CATALAN tests
python -m pytest move_signal/tests/ -q            # move-signal tests
python -m pytest quant_engine/tests/test_membership.py  # Single Python test file
```

Before calling a change done, run `/verify` (`.claude/skills/verify/`). It runs these suites, loads the Move Signal page, checks the CATALAN archive for missing days, and checks that the change reaches the branch that runs it.

### Health checks
```bash
curl http://localhost:3000/health
curl http://localhost:5001/health
```

## Architecture

**Dual-engine design:**
- **Node.js/Express** (port 3000) — web server, API gateway, portfolio management, Turso writes
- **Python/FastAPI** (port 5001) — data service: EOD gap-fills (sector indices, delivery), India VIX and FII/DII syncs, table freshness
- **Turso (libSQL cloud)** — single source of truth; Node and the Python sync endpoints write, everything reads. Access via `@libsql/client` (Node) or `quant_engine/data/turso_client.py` (Python). Credentials in `.env` (`TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`). Legacy `data/portfolio.db` was retired 2026-04-18.

The Node sync orchestrator (`src/services/syncOrchestrator.js`) calls the Python sync endpoints over HTTP. The Python service fetches NSE data for those syncs and reads/writes Turso.

**Retired 2026-12-14:** the directional scoring engine (factors, IC weights, The Sicilian), the Random Forest and meta-labeler models, strategies, the backtester, index analysis, signal quality, the sentiment pipeline and the signal queue / live-trading path were removed — no edge survived point-in-time tests and costs. Read `wiki/concepts/retired_engine_2026_12.md` before re-adding anything similar; files can be restored from commit `c14964b`.

### Node.js backend (`src/`)
- `server.js` — Express app entry point
- `routes/api.js` — All API endpoints
- `services/` — data fetching (Angel One primary for prices, intraday candles and OI; Alpha Vantage fallback; RapidAPI for fundamentals), the EOD sync orchestrator, fund service
- `analysis/` — Technical indicators (RSI, MACD, Bollinger Bands), risk metrics (Beta, Sharpe, VaR), correlation matrix
- `database/db.js` — Turso schema and all query functions
- `config/portfolio.js` — 15 NSE stocks with quantities and buy prices; `config/settings.js` — indicator parameters

### Python data service (`quant_engine/`)
- `main.py` — FastAPI app
- `routers/data_sync.py` — `/api/sync/eod`, `/api/sync/vix`, `/api/sync/fii`, `/api/data/freshness`
- `data/loader.py` — reads price history from Turso; `data/membership.py` — point-in-time index membership (also used by CATALAN)
- `data/nse_fetcher.py` — Direct NSE India VIX fetcher (session-based, auto-chunks >1yr ranges); `data/backfill_*.py` — CLI backfills (VIX/regime, FII/DII, sector indices, delivery, bulk deals, earnings, bhavcopy, F&O OI, membership)

### Move signal (`move_signal/`)
- Personal "which stocks may move" attention list (plan: `data/claude_code_handoff.md`, untracked; design: `wiki/concepts/move_signal.md`). Never outputs buy, sell or targets.
- `materiality.py` — M1 size score per filing (high/medium/low, direction, reason, evidence quote) from CATALAN's local store, read-only. Dry run by default; `--live` calls Gemini with its own key `MOVE_SIGNAL_GEMINI_API_KEY` (never CATALAN's quota). Results in Turso, tables `move_signal_*` (`store.py`; the old local file `move_signal/move_signal.db` was copied over on 2026-12-14 and is kept as a gitignored backup).
- `results_calendar.py` — M2: results board meetings from NSE's event calendar into `move_signal_events_calendar` (first and last seen), `--soon` for the next 3 trading days (`sessions.py`, NSE holidays in `nse_holidays.json`), `--refresh-results` to update `earnings_events`, and the pass test (`--check-coverage`, `--check-lead`). Dry run by default; one NSE request per run. Scheduled daily for 05:53 IST as the GitHub Action `.github/workflows/move-signal-calendar.yml` (from `main`, Turso repo secrets); GitHub often starts it hours late. Watchlist: the NIFTY 50 since 2026-12-15.
- `nse_daily.py` — M3, part one: NSE's daily delivery file (`MTO_DDMMYYYY.DAT`) and bulk/block deal files for the holdings and watchlist (60 stocks), into `move_signal_delivery`, `move_signal_deals` and `move_signal_nse_files` (one row per file and session). Three plain files from nsearchives, 3 s apart, about 20:00 IST; missed delivery files are caught up (5 sessions). History copied once from `delivery_data` (`--seed`). `--flags`: delivery spike (at least 1.3 times its 20-session median) and deals. Dry run by default. Runs every 2 hours as the GitHub Action `.github/workflows/move-signal-nse.yml` (`--counts-only`: the log is public, so no stock names); most runs ask NSE for nothing. `move_signal/scheduled/` holds an unused launchd setup for the Mac: macOS blocks background jobs from reading `~/Desktop`, so it can't run this project from there.
- Page `public/move-signal.html` (`js/moveSignal.js`), `GET /api/move-signal/filings` and `GET /api/move-signal/results-soon` (`src/services/moveSignalService.js`): read-only view of the `move_signal_*` tables in Turso. The scorer copies each filing's company, headline and link into its own rows, so the Node side never reads CATALAN's store.

### Frontend (`public/`)
- Vanilla JS SPA — no framework
- `js/app.js` (~1250 lines) — dashboard logic; `js/fund.js` — fund page; `risk.html` — risk monitor (alerts only); `move-signal.html` — scored filings (read-only)
- Charts via Chart.js

### Caching strategy
Historical OHLCV data is cached in SQLite to minimize paid RapidAPI calls. Current quotes are derived from cached data; force-refresh triggers a new API call.

## Key environment variables

```
RAPIDAPI_KEY        # Fundamentals — Indian Stock Exchange API via RapidAPI (_2/_3/_4 rotate)
ALPHAVANTAGE_KEYS   # Optional fallback, comma-separated for rotation
PORT                # Node server port (default 3000)
```

## Live trading (retired)

The signal queue and live-trading path were removed on 2026-12-14. `wiki/live_trading_checklist.md` is kept as history only.
