import express from 'express';
import { portfolio, getStocksBySector } from '../config/portfolio.js';
import {
  getHistoricalData,
  getPortfolioSummary,
  getQuote,
  getBenchmarkData
} from '../services/stockData.js';
import { getFullAnalysis } from '../analysis/technicals.js';
import {
  buildCorrelationMatrix,
  findHighCorrelations,
  analyzeDiversification
} from '../analysis/correlation.js';
import { getFullRiskAnalysis } from '../analysis/risk.js';
import {
  syncAllFundamentals,
  getFundamentals,
  getAllFundamentals,
  getFundamentalsSyncDate
} from '../services/fundamentalsService.js';
import {
  createAlert,
  getActiveAlerts,
  triggerAlert,
  getAnalystRatings,
  getShareholding,
  getSectorMomentum,
  getBulkDeals,
  saveRiskAlerts,
  getRecentRiskAlerts,
  acknowledgeRiskAlert,
  getIVCollectionStatus,
} from '../database/db.js';
import { runRiskChecks } from '../risk/riskManager.js';
import { createEodPriceProvider } from '../risk/priceProvider.js';
import { riskLimits } from '../config/riskLimits.js';
import { getEquityMovers } from '../services/angelOneMarketData.js';
import { openPaperCondor, getPaperBook } from '../services/paperCondorService.js';
import { runEodSync } from '../services/syncOrchestrator.js';
import { getScoredFilings, getUpcomingResults } from '../services/moveSignalService.js';

const router = express.Router();

// ============================================
// Portfolio Endpoints
// ============================================

/**
 * GET /api/portfolio
 * Get portfolio summary with current prices
 */
router.get('/portfolio', async (req, res) => {
  try {
    const forceRefresh = req.query.force === 'true';
    const summary = await getPortfolioSummary(forceRefresh);
    res.json(summary);
  } catch (error) {
    console.error('Portfolio error:', error);
    res.status(500).json({ error: 'Failed to fetch portfolio data' });
  }
});

/**
 * GET /api/portfolio/sectors
 * Get stocks grouped by sector
 */
router.get('/portfolio/sectors', (req, res) => {
  try {
    const sectors = getStocksBySector();
    res.json(sectors);
  } catch (error) {
    res.status(500).json({ error: 'Failed to get sector data' });
  }
});

// ============================================
// Stock Endpoints
// ============================================

/**
 * GET /api/stock/:symbol
 * Get detailed info for a single stock
 */
router.get('/stock/:symbol', async (req, res) => {
  try {
    const { symbol } = req.params;
    const stock = portfolio.find(
      s => s.displaySymbol.toLowerCase() === symbol.toLowerCase() ||
        s.symbol.toLowerCase() === symbol.toLowerCase()
    );

    if (!stock) {
      return res.status(404).json({ error: 'Stock not found in portfolio' });
    }

    const quote = await getQuote(stock.symbol);
    const historical = await getHistoricalData(stock.symbol, '1y');

    res.json({
      ...stock,
      quote,
      historical: historical.slice(-30) // Last 30 days
    });
  } catch (error) {
    console.error('Stock error:', error);
    res.status(500).json({ error: 'Failed to fetch stock data' });
  }
});

/**
 * GET /api/stock/:symbol/history
 * Get historical data for a stock
 */
router.get('/stock/:symbol/history', async (req, res) => {
  try {
    const { symbol } = req.params;
    const { period = '1y' } = req.query;

    const stock = portfolio.find(
      s => s.displaySymbol.toLowerCase() === symbol.toLowerCase() ||
        s.symbol.toLowerCase() === symbol.toLowerCase()
    );

    if (!stock) {
      return res.status(404).json({ error: 'Stock not found in portfolio' });
    }

    const historical = await getHistoricalData(stock.symbol, period);
    res.json({ symbol: stock.displaySymbol, period, data: historical });
  } catch (error) {
    res.status(500).json({ error: 'Failed to fetch historical data' });
  }
});

// ============================================
// Analysis Endpoints
// ============================================

/**
 * GET /api/analysis/technicals/:symbol
 * Get technical analysis for a stock
 */
router.get('/analysis/technicals/:symbol', async (req, res) => {
  try {
    const { symbol } = req.params;

    const stock = portfolio.find(
      s => s.displaySymbol.toLowerCase() === symbol.toLowerCase() ||
        s.symbol.toLowerCase() === symbol.toLowerCase()
    );

    if (!stock) {
      return res.status(404).json({ error: 'Stock not found in portfolio' });
    }

    const historical = await getHistoricalData(stock.symbol, '1y');

    if (historical.length === 0) {
      return res.status(404).json({ error: 'No historical data available' });
    }

    const analysis = getFullAnalysis(historical);

    res.json({
      symbol: stock.displaySymbol,
      name: stock.name,
      analysis,
      dataPoints: historical.length
    });
  } catch (error) {
    console.error('Analysis error:', error);
    res.status(500).json({ error: 'Failed to perform technical analysis' });
  }
});

/**
 * GET /api/analysis/correlation
 * Get correlation matrix for portfolio
 */
router.get('/analysis/correlation', async (req, res) => {
  try {
    const { days = 90 } = req.query;
    const matrix = await buildCorrelationMatrix(parseInt(days));
    res.json(matrix);
  } catch (error) {
    console.error('Correlation error:', error);
    res.status(500).json({ error: 'Failed to calculate correlations' });
  }
});

/**
 * GET /api/analysis/high-correlations
 * Get highly correlated stock pairs
 */
router.get('/analysis/high-correlations', async (req, res) => {
  try {
    const { threshold = 0.7, days = 90 } = req.query;
    const result = await findHighCorrelations(parseFloat(threshold), parseInt(days));
    res.json(result);
  } catch (error) {
    res.status(500).json({ error: 'Failed to find correlations' });
  }
});

/**
 * GET /api/analysis/diversification
 * Analyze portfolio diversification
 */
router.get('/analysis/diversification', async (req, res) => {
  try {
    const { days = 90 } = req.query;
    const analysis = await analyzeDiversification(parseInt(days));
    res.json(analysis);
  } catch (error) {
    res.status(500).json({ error: 'Failed to analyze diversification' });
  }
});

/**
 * GET /api/analysis/risk/:symbol
 * Get risk metrics for a stock
 */
router.get('/analysis/risk/:symbol', async (req, res) => {
  try {
    const { symbol } = req.params;

    const stock = portfolio.find(
      s => s.displaySymbol.toLowerCase() === symbol.toLowerCase() ||
        s.symbol.toLowerCase() === symbol.toLowerCase()
    );

    if (!stock) {
      return res.status(404).json({ error: 'Stock not found in portfolio' });
    }

    const riskAnalysis = await getFullRiskAnalysis(stock.symbol);

    res.json({
      symbol: stock.displaySymbol,
      name: stock.name,
      risk: riskAnalysis
    });
  } catch (error) {
    console.error('Risk analysis error:', error);
    res.status(500).json({ error: 'Failed to perform risk analysis' });
  }
});

// ============================================
// Alerts Endpoints
// ============================================

/**
 * GET /api/alerts
 * Get all active alerts
 */
router.get('/alerts', async (req, res) => {
  try {
    const alerts = await getActiveAlerts();
    res.json({ alerts });
  } catch (error) {
    res.status(500).json({ error: 'Failed to fetch alerts' });
  }
});

/**
 * GET /api/move-signal/filings?prompt=<hash>
 * Scored exchange filings from the move_signal_* tables in Turso (read-only).
 * An attention list: never buy, sell or a price target.
 */
router.get('/move-signal/filings', async (req, res) => {
  try {
    const prompt = typeof req.query.prompt === 'string' ? req.query.prompt : undefined;
    res.json(await getScoredFilings({ prompt }));
  } catch (error) {
    console.error('[moveSignal] could not read results:', error.message);
    res.status(500).json({ error: 'Failed to read move-signal results' });
  }
});

/**
 * GET /api/move-signal/results-soon
 * Results meetings (holdings, watchlist, NIFTY 500) from today to the third
 * trading day ahead, from NSE's event calendar as saved by
 * move_signal/results_calendar.py (read-only).
 */
router.get('/move-signal/results-soon', async (req, res) => {
  try {
    res.json(await getUpcomingResults());
  } catch (error) {
    console.error('[moveSignal] could not read the results calendar:', error.message);
    res.status(500).json({ error: 'Failed to read the results calendar' });
  }
});

/**
 * POST /api/alerts
 * Create a new price alert
 */
router.post('/alerts', async (req, res) => {
  try {
    const { symbol, type, threshold, direction } = req.body;

    if (!symbol || !threshold || !direction) {
      return res.status(400).json({ error: 'Missing required fields' });
    }

    const stock = portfolio.find(
      s => s.displaySymbol.toLowerCase() === symbol.toLowerCase()
    );

    if (!stock) {
      return res.status(404).json({ error: 'Stock not found in portfolio' });
    }

    const alertId = await createAlert(stock.symbol, type || 'price', threshold, direction);

    res.json({
      success: true,
      alertId,
      message: `Alert created: ${symbol} ${direction} ₹${threshold}`
    });
  } catch (error) {
    res.status(500).json({ error: 'Failed to create alert' });
  }
});

/**
 * DELETE /api/alerts/:id
 * Delete an alert
 */
router.delete('/alerts/:id', async (req, res) => {
  try {
    await triggerAlert(parseInt(req.params.id));
    res.json({ success: true });
  } catch (error) {
    res.status(500).json({ error: 'Failed to delete alert' });
  }
});

// ============================================
// Sync Endpoints
// ============================================

/**
 * POST /api/portfolio/sync
 * Force-refresh ALL portfolio + index data into SQLite (single source of truth).
 * After this completes, both the Node.js portfolio endpoints and the Python
 * quant engine will read today's prices from the same up-to-date DB.
 */
router.post('/portfolio/sync', async (req, res) => {
  try {
    // Full pipeline lives in syncOrchestrator so the GH Actions worker and the
    // in-process cron run the exact same code path as this button.
    const result = await runEodSync();
    res.json({
      ...result,
      message: `Refreshed ${result.synced} holdings in database`,
      timestamp: new Date().toISOString()
    });
  } catch (error) {
    console.error('[ForceSync] Error:', error);
    res.status(500).json({ success: false, error: 'Failed to sync portfolio data' });
  }
});

/**
 * POST /api/sync/benchmark
 * Manually trigger NIFTY 50 benchmark data sync
 */
router.post('/sync/benchmark', async (req, res) => {
  try {
    const forceRefresh = req.query.force === 'true';
    console.log(`[API] Syncing NIFTY 50 benchmark data (force=${forceRefresh})...`);
    const data = await getBenchmarkData('1y', forceRefresh);
    res.json({
      success: true,
      message: `NIFTY 50 benchmark data synced successfully`,
      dataPoints: data.length
    });
  } catch (error) {
    console.error('Benchmark sync error:', error);
    res.status(500).json({ error: 'Failed to sync benchmark data' });
  }
});


// ============================================
// News Endpoints
// ============================================

/**
 * GET /api/news
 * Fetch latest news related to portfolio stocks
 */
// ============================================
// News Endpoints
// ============================================

router.get('/news', async (req, res) => {
  try {

    const token = process.env.NEWS_API_TOKEN;

    if (!token) {
      return res.status(500).json({
        success: false,
        message: "NEWS_API_TOKEN not configured"
      });
    }

    const url = `https://api.marketaux.com/v1/news/all?language=en&limit=10&api_token=${token}`;

    const response = await fetch(url);

    if (!response.ok) {
      throw new Error(`MarketAux API error: ${response.status}`);
    }

    const result = await response.json();

    const articles = result.data || [];

    // Sort latest first
    articles.sort(
      (a, b) => new Date(b.published_at) - new Date(a.published_at)
    );

    res.json({
      success: true,
      count: articles.length,
      news: articles
    });

  } catch (error) {

    console.error("News API error:", error.message);

    res.status(500).json({
      success: false,
      message: "Failed to fetch news",
      error: error.message
    });

  }
});


// ============================================
// Fundamentals — RapidAPI Stock Fundamentals
// ============================================

/**
 * POST /api/fundamentals/sync
 * Triggers a full sync of fundamental data for all portfolio stocks.
 * This calls the RapidAPI, so it's expensive — only on explicit button press.
 */
router.post('/fundamentals/sync', async (req, res) => {
  try {
    console.log('[Fundamentals] Sync triggered via API...');
    const result = await syncAllFundamentals();
    res.json({ success: true, ...result });
  } catch (error) {
    console.error('Fundamentals sync error:', error);
    res.status(500).json({ error: 'Failed to sync fundamentals', message: error.message });
  }
});

/**
 * GET /api/fundamentals/:symbol
 * Returns cached fundamental data for a single stock.
 */
router.get('/fundamentals/:symbol', async (req, res) => {
  try {
    const symbol = req.params.symbol.toUpperCase();
    const data = await getFundamentals(symbol);
    if (!data) {
      return res.status(404).json({ error: `No fundamental data for ${symbol}. Run sync first.` });
    }
    res.json(data);
  } catch (error) {
    console.error('Fundamentals get error:', error);
    res.status(500).json({ error: 'Failed to get fundamentals' });
  }
});

/**
 * GET /api/fundamentals
 * Returns cached fundamental data for all stocks + sync metadata.
 */
router.get('/fundamentals', async (req, res) => {
  try {
    const data = await getAllFundamentals();
    const syncInfo = await getFundamentalsSyncDate();
    res.json({ stocks: data, syncInfo });
  } catch (error) {
    console.error('Fundamentals list error:', error);
    res.status(500).json({ error: 'Failed to list fundamentals' });
  }
});

/**
 * GET /api/fundamentals/:symbol/analyst
 * Returns analyst ratings for a stock
 */
router.get('/fundamentals/:symbol/analyst', async (req, res) => {
  try {
    const symbol = req.params.symbol.toUpperCase();
    const data = await getAnalystRatings(symbol);
    res.json(data || {});
  } catch (error) {
    console.error('Fundamentals analyst error:', error);
    res.status(500).json({ error: 'Failed to get analyst ratings' });
  }
});

/**
 * GET /api/fundamentals/:symbol/shareholding
 * Returns shareholding pattern for a stock
 */
router.get('/fundamentals/:symbol/shareholding', async (req, res) => {
  try {
    const symbol = req.params.symbol.toUpperCase();
    const data = await getShareholding(symbol);
    res.json(data);
  } catch (error) {
    console.error('Fundamentals shareholding error:', error);
    res.status(500).json({ error: 'Failed to get shareholding data' });
  }
});

// ============================================
// Sectors
// ============================================

/**
 * GET /api/sectors/momentum
 * Returns computed sector momentum scores
 */
router.get('/sectors/momentum', async (req, res) => {
  try {
    const data = await getSectorMomentum();
    res.json(data);
  } catch (error) {
    console.error('Sector momentum error:', error);
    res.status(500).json({ error: 'Failed to get sector momentum' });
  }
});

// ============================================
// Market Movers (daily winners / losers)
// ============================================

/**
 * GET /api/market/movers
 * Daily biggest winners and losers in the NSE cash/equity segment, computed by
 * scanning the F&O stock universe via Angel quotes. Up to 5 each, tagged with
 * sector. Query param: limit (default 5, max 10).
 */
router.get('/market/movers', async (req, res) => {
  try {
    const limit = Math.min(parseInt(req.query.limit, 10) || 5, 10);
    const data = await getEquityMovers(limit);
    res.json(data);
  } catch (error) {
    console.error('Market movers error:', error.message);
    res.status(502).json({ error: 'Failed to fetch market movers' });
  }
});

/**
 * Paper condor book (SIC-92) — simulated defined-risk monthly structure.
 * POST opens one for the currently tracked expiry (idempotent per expiry);
 * GET returns all positions + settled P&L. No broker orders, ever.
 */
router.post('/paper-condor/open', async (req, res) => {
  try {
    const result = await openPaperCondor('NIFTY');
    res.status(result.ok ? 200 : 409).json(result);
  } catch (error) {
    console.error('Paper condor open error:', error.message);
    res.status(500).json({ ok: false, error: error.message });
  }
});

router.get('/paper-condor', async (req, res) => {
  try {
    res.json(await getPaperBook());
  } catch (error) {
    console.error('Paper book error:', error.message);
    res.status(500).json({ error: 'Failed to read paper book' });
  }
});

/**
 * GET /api/iv-collection
 * SIC-92 VRP phase-2 data-collection progress: how many daily NIFTY chain
 * snapshots exist, the latest ATM IV / 25Δ skew, and the recent series for
 * the dashboard progress card. Gate runs at 60 collected trading days.
 */
router.get('/iv-collection', async (req, res) => {
  try {
    const status = await getIVCollectionStatus('NIFTY');
    res.json({ ...status, gateDays: 60 });
  } catch (error) {
    console.error('IV collection status error:', error.message);
    res.status(500).json({ error: 'Failed to read IV collection status' });
  }
});

// ============================================
// Bulk / Block Deals
// ============================================

/**
 * GET /api/bulk-deals/:symbol
 * Returns the most recent bulk and block deals for a stock.
 * Query param: limit (default 20)
 */
router.get('/bulk-deals/:symbol', async (req, res) => {
  try {
    const symbol = req.params.symbol.toUpperCase();
    const limit = parseInt(req.query.limit) || 20;
    const deals = await getBulkDeals(symbol, limit);
    res.json({ symbol, deals });
  } catch (error) {
    console.error('Bulk deals error:', error);
    res.status(500).json({ error: 'Failed to fetch bulk deals' });
  }
});

// ============================================
// Risk Management (C3)
// ============================================
//
// All risk checks are on-demand. There is no cron — the system runs
// on localhost and is not guaranteed to be up during market hours.
// Callers that matter: the dashboard (GET /api/risk/status) and manual
// refreshes from the UI.

/**
 * POST /api/risk/check
 * Run all risk checks against the current portfolio and persist the
 * resulting alerts. Returns the full check result.
 */
router.post('/risk/check', async (req, res) => {
  try {
    const priceProvider = createEodPriceProvider(60);
    const result = await runRiskChecks(portfolio, priceProvider);
    if (result.alerts.length > 0) {
      await saveRiskAlerts(result.alerts);
    }
    res.json(result);
  } catch (err) {
    console.error('Risk check error:', err);
    res.status(500).json({ error: 'Failed to run risk checks', detail: err.message });
  }
});

/**
 * GET /api/risk/status
 * Lightweight view: runs the risk manager but does NOT persist alerts.
 * Returns halt status, counts, and exposures for dashboard display.
 */
router.get('/risk/status', async (req, res) => {
  try {
    const priceProvider = createEodPriceProvider(60);
    const result = await runRiskChecks(portfolio, priceProvider);
    res.json({
      checkedAt: result.checkedAt,
      tradingHalted: result.tradingHalted,
      alertCount: result.alertCount,
      alerts: result.alerts,
      circuitBreaker: result.circuitBreaker,
      sectorExposures: result.sector.exposures,
      sectorBreaches: result.sector.breaches,
      positionsChecked: result.positionsChecked,
      errors: result.errors,
      limits: {
        dailyCircuitBreakerPct: riskLimits.portfolio.dailyCircuitBreakerPct,
        maxSectorConcentrationPct: riskLimits.portfolio.maxSectorConcentrationPct,
      },
    });
  } catch (err) {
    console.error('Risk status error:', err);
    res.status(500).json({ error: 'Failed to fetch risk status', detail: err.message });
  }
});

/**
 * GET /api/risk/alerts
 * Return persisted alerts. Query: ?limit=100&unack=true
 */
router.get('/risk/alerts', async (req, res) => {
  try {
    const limit = parseInt(req.query.limit, 10) || 100;
    const onlyUnacknowledged = req.query.unack === 'true';
    const alerts = await getRecentRiskAlerts({ limit, onlyUnacknowledged });
    res.json({ count: alerts.length, alerts });
  } catch (err) {
    console.error('Risk alerts error:', err);
    res.status(500).json({ error: 'Failed to fetch risk alerts', detail: err.message });
  }
});

/**
 * POST /api/risk/alerts/:id/acknowledge
 */
router.post('/risk/alerts/:id/acknowledge', async (req, res) => {
  try {
    const id = parseInt(req.params.id, 10);
    const changed = await acknowledgeRiskAlert(id);
    res.json({ acknowledged: changed > 0 });
  } catch (err) {
    console.error('Acknowledge alert error:', err);
    res.status(500).json({ error: 'Failed to acknowledge alert', detail: err.message });
  }
});

// console.log("NEWS TOKEN:", process.env.NEWS_API_TOKEN);
export default router;
