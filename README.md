# 📈 Stock Portfolio Analyzer

A self-hosted web app for tracking a personal portfolio of Indian (NSE/BSE) stocks: a live dashboard, per-stock technical and risk analysis, fundamentals, correlation, alerts and market data syncs, backed by a cloud Turso (libSQL) database and a two-server setup (Node.js + Python).

> **2026-12-14: the directional trading engine was retired.** The multi-factor scores, "The Sicilian" verdicts, the Random Forest and meta-labeler models, the backtester, index analysis, signal quality, and the signal queue were removed. Tests on point-in-time data showed no edge after costs. The reasons, and how to restore any file from git history, are in [`wiki/concepts/retired_engine_2026_12.md`](wiki/concepts/retired_engine_2026_12.md). Next up is a personal "which stocks may move" watchlist built on the data layer and CATALAN filings.

---

## Screenshots

### 🏠 Dashboard

![Dashboard](docs/dashboard.png)

### 📈 Technical Analysis

![Analysis](docs/analysis.png)

---

## Feature Overview

### 📊 Interactive Dashboard
- **Holdings table**: LTP, net change, invested amount, current value, P&L (absolute + %)
- **Portfolio summary cards**: total investment, current value, total P&L, today's change
- **Sector allocation donut chart** and **Top Performers bar chart**
- **Daily market movers** across F&O underlyings (Angel One quotes)
- **Force Sync** button: refreshes prices (Angel One primary, Alpha Vantage fallback) and syncs FII/DII flows, bulk/block deals, PCR/OI buildup, India VIX, sector indices, delivery data and intraday candles, then reports which tables are stale
- **Fetch Fundamentals** button: pulls company financials, analyst ratings and shareholding patterns from RapidAPI (on demand, with key rotation)

### 📈 Per-stock Analysis
- Technical indicators (RSI, MACD, SMA20/50, Bollinger) and risk metrics (beta vs NIFTY 50, volatility, Sharpe, max drawdown, VaR)
- Fundamentals, analyst consensus, shareholding pattern, bulk/block deals and sector momentum

### 🛡️ Risk Monitor (`risk.html`)
- Stop-loss, daily drawdown (circuit breaker) and sector-concentration checks on your holdings. Alerts only; nothing places orders.

### 💼 Fund (`fund.html`)
- Multi-sleeve fund ledger and NAV (parked at ₹0 since August 2026).

### 🔗 Miscellaneous (`miscellaneous.html`)
- Portfolio correlation matrix, diversification score, price alerts and a MarketAux news feed.

---

## Data collected

| Data | Source | Table |
|---|---|---|
| Daily OHLCV | Angel One historical (Alpha Vantage fallback) | `price_history` |
| 15-minute candles | Angel One | `intraday_candles` |
| India VIX, FII/DII cash flows | NSE (Python `/api/sync/vix`, `/api/sync/fii`) | `market_regime` |
| Sector indices, delivery % | NSE archives (Python `/api/sync/eod`) | `sector_indices`, `delivery_data` |
| Bulk and block deals | NSE | `bulk_block_deals` |
| PCR and OI buildup | Angel One | `pcr_history`, `oi_buildup` |
| Results broadcasts | NSE (`quant_engine/data/backfill_earnings.py`) | `earnings_events` |
| Fundamentals | RapidAPI (Indian Stock Exchange API2) | `stock_fundamentals`, `stock_financials`, `stock_analyst_ratings`, `stock_shareholding`, `stock_peer_comparison` |
| Exchange filings | NSE corporate announcements (CATALAN, daily GitHub Action) | CATALAN's local SQLite store |

---

## Technology Stack

| Layer | Technology |
|---|---|
| **Frontend** | Vanilla JavaScript (ES6+), HTML5, CSS3, Chart.js 4 |
| **Backend** | Node.js, Express.js (port 3000) |
| **Data service** | Python 3, FastAPI, NumPy, Pandas, uvicorn (port 5001) |
| **Database** | Turso (libSQL, cloud-hosted) |
| **Market data** | Angel One SmartAPI, NSE India, Alpha Vantage, Yahoo Finance (fallback) |
| **Fundamentals** | RapidAPI (Indian Stock Exchange API2) |
| **News** | MarketAux API |

---

## Local Setup

### 1. Clone the repository
```bash
git clone <your-repo-url>
cd PersonalStockAnalyser
```

### 2. Install dependencies
```bash
npm install
pip install -r quant_engine/requirements.txt
```

### 3. Configure environment variables
Copy `.env.example` to `.env` and fill in your keys:
```env
PORT=3000
NODE_ENV=development

# Turso (cloud database)
TURSO_DATABASE_URL=libsql://your-db.turso.io
TURSO_AUTH_TOKEN=your_turso_token

# RapidAPI (Indian Stock Exchange API2) — fundamentals
RAPIDAPI_KEY=your_key_here
RAPIDAPI_KEY_2=your_backup_key
RAPIDAPI_KEY_3=your_backup_key

# AlphaVantage — price fallback and weekly OHLCV backfill
ALPHAVANTAGE_KEYS="KEY1,KEY2,KEY3"

# MarketAux — for news feed
NEWS_API_TOKEN=your_news_token

# Email alerts (optional)
EMAIL_USER=your-email@gmail.com
EMAIL_PASS=your-app-password
```

### 4. Start the application
```bash
npm run dev:all
```
This starts both the Node.js Express server (`:3000`) and the Python FastAPI data service (`:5001`) concurrently.

### 5. Access the app
Navigate to `http://localhost:3000`

---

## Scripts

| Command | Description |
|---|---|
| `npm run dev:all` | Start both Node.js + Python servers |
| `npm run stop` | Kill both servers (clears ports 3000 & 5001) |
| `npm run stop && npm run dev:all` | Clean restart |
| `node scripts/backfill-price-gaps.mjs` | Fill missing dates in `price_history` (dry run unless `--apply`) |
| `python -m quant_engine.data.av_weekly_backfill` | Backfill weekly OHLCV via AlphaVantage |

---

## Architecture

```
Browser (port 3000)
    ↕ REST API
Node.js / Express
    ├─ /api/portfolio, /api/stock/*      → Turso (cached prices) + Angel One
    ├─ /api/analysis/*                   → technicals, risk, correlation (Node)
    ├─ /api/fundamentals/*               → Turso (cached RapidAPI fundamentals)
    ├─ /api/risk/*                       → stop-loss / drawdown / sector checks
    ├─ /api/fund/*                       → fund ledger and NAV
    └─ /api/portfolio/sync               → full EOD sync (src/services/syncOrchestrator.js)

Python FastAPI (port 5001)
    ├─ /api/sync/eod                     → sector indices + delivery gap-fill
    ├─ /api/sync/vix, /api/sync/fii      → India VIX and FII/DII flows
    └─ /api/data/freshness               → per-table staleness report

Turso (libSQL cloud)
    price_history, intraday_candles, sector_indices, delivery_data,
    market_regime, bulk_block_deals, oi_buildup, pcr_history,
    earnings_events, fundamentals tables, fund tables, risk_alerts
```

---

## License
MIT
