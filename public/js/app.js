/**
 * Stock Portfolio Analyzer - Frontend Application
 */

const API_BASE = '/api';

// State
let portfolioData = null;
let charts = {};

// =============================================
// Initialization
// =============================================

document.addEventListener('DOMContentLoaded', () => {
  initNavigation();
  initModals();
  loadPortfolio();
  loadMarketMovers();
  loadIVCollection();
  loadPaperBook();
  const condorBtn = document.getElementById('openCondorBtn');
  if (condorBtn) condorBtn.addEventListener('click', openPaperCondor);
  checkMarketStatus();

  // Auto-refresh every 5 minutes
  setInterval(loadPortfolio, 5 * 60 * 1000);
  setInterval(loadMarketMovers, 5 * 60 * 1000);
});

// =============================================
// Navigation
// =============================================

function initNavigation() {
  const navLinks = document.querySelectorAll('.nav-link');

  navLinks.forEach(link => {
    link.addEventListener('click', (e) => {
      const sectionId = link.dataset.section;

      // Only hijack navigation if it's a single-page section link
      if (!sectionId) {
        return; // Let normal HTML href navigation happen
      }

      e.preventDefault();

      // Update active states
      navLinks.forEach(l => l.classList.remove('active'));
      link.classList.add('active');

      // Show section if it exists on current page
      document.querySelectorAll('.section').forEach(s => s.classList.remove('active'));
      const sectionEl = document.getElementById(sectionId);
      if (sectionEl) {
        sectionEl.classList.add('active');
      }

    });
  });

  // Fetch Fundamentals button
  document.getElementById('fetchFundamentalsBtn').addEventListener('click', fetchFundamentals);
  document.getElementById('forceSyncBtn').addEventListener('click', forceSyncPortfolio);
}

// =============================================
// News
// =============================================

async function loadNews() {
  const container = document.getElementById("newsContainer");
  container.innerHTML = "Loading news...";

  try {
    const response = await fetch(`${API_BASE}/news`);
    const result = await response.json();

    const news = result.news;

    if (!news || news.length === 0) {
      container.innerHTML = "<p>No news available</p>";
      return;
    }

    container.innerHTML = news.map(article => `
      <div style="margin-bottom:20px;border-bottom:1px solid #333;padding-bottom:15px;">
        <h3>${article.title}</h3>
        <p style="color:#94a3b8;font-size:14px;">
          ${new Date(article.published_at).toLocaleString()}
        </p>
        <p>${article.description || ""}</p>
        <a href="${article.url}" target="_blank">Read more →</a>
      </div>
    `).join("");

  } catch (error) {
    console.error(error);
    container.innerHTML = "<p>Failed to load news</p>";
  }
}

// =============================================
// Portfolio Loading
// =============================================

async function loadPortfolio() {
  try {
    const response = await fetch(`${API_BASE}/portfolio`);
    if (!response.ok) throw new Error('Failed to fetch portfolio');

    portfolioData = await response.json();
    renderPortfolio(portfolioData);
    renderCharts(portfolioData);
    populateStockSelectors(portfolioData.holdings);
    updateLastUpdated();

  } catch (error) {
    console.error('Error loading portfolio:', error);
    showToast('Failed to load portfolio data', 'error');
  }
}

async function forceSyncPortfolio() {
  const btn = document.getElementById('forceSyncBtn');
  try {
    btn.innerHTML = '<span class="loading-spinner" style="display:inline-block;width:12px;height:12px;border:2px solid #fff;border-bottom-color:transparent;border-radius:50%;margin-right:5px;animation:spin 0.8s linear infinite;"></span> Syncing...';
    btn.disabled = true;

    // Phase 1: Write fresh OHLCV data to SQLite (single source of truth)
    const syncRes = await fetch(`${API_BASE}/portfolio/sync`, { method: 'POST' });
    if (!syncRes.ok) throw new Error('Failed to sync data to database');
    const syncData = await syncRes.json();
    console.log(`[ForceSync] DB updated: ${syncData.synced} holdings`);

    // Phase 2: Re-fetch portfolio summary from the now-updated DB
    const portfolioRes = await fetch(`${API_BASE}/portfolio`);
    if (!portfolioRes.ok) throw new Error('Failed to load portfolio from DB');
    portfolioData = await portfolioRes.json();
    renderPortfolio(portfolioData);
    renderCharts(portfolioData);
    populateStockSelectors(portfolioData.holdings);
    updateLastUpdated();

    // Freshness alerting: warn when any data table is still stale after the sync.
    const fresh = syncData.freshness;
    if (fresh && fresh.any_stale) {
      const staleNames = Object.entries(fresh.tables)
        .filter(([, t]) => t.stale)
        .map(([name, t]) => `${name} (last: ${t.max_date ?? 'empty'})`);
      console.warn('[ForceSync] Stale tables:', staleNames);
      showToast(`Synced, but stale data: ${staleNames.join(', ')}`, 'warning');
    } else {
      showToast('Successfully synchronized all pages from latest market data', 'success');
    }

  } catch (error) {
    console.error('Error force syncing portfolio:', error);
    showToast('Failed to synchronize market data', 'error');
  } finally {
    btn.innerHTML = '<span class="btn-icon">⚡</span> Force Sync';
    btn.disabled = false;
  }
}

// =============================================
// Fetch Fundamentals (RapidAPI)
// =============================================
async function fetchFundamentals() {
  const btn = document.getElementById('fetchFundamentalsBtn');
  try {
    btn.innerHTML = '<span class="loading-spinner" style="display:inline-block;width:12px;height:12px;border:2px solid #fff;border-bottom-color:transparent;border-radius:50%;margin-right:5px;animation:spin 0.8s linear infinite;"></span> Fetching...';
    btn.disabled = true;

    showToast('📊 Fetching fundamentals from RapidAPI... This may take 15-20 seconds', 'info');

    const res = await fetch(`${API_BASE}/fundamentals/sync`, { method: 'POST' });
    if (!res.ok) throw new Error('Failed to sync fundamentals');
    const data = await res.json();

    const { summary } = data;
    showToast(`📊 Fundamentals synced: ${summary.success}/${summary.total} stocks fetched successfully`, 'success');

  } catch (error) {
    console.error('Error fetching fundamentals:', error);
    showToast('Failed to fetch fundamentals data', 'error');
  } finally {
    btn.innerHTML = '<span class="btn-icon">📊</span> Fetch Fundamentals';
    btn.disabled = false;
  }
}

// =============================================
// Render Fundamentals Card (Analysis Tab)
// =============================================
function renderFundamentalsCard(f) {
  const fmt = (v, decimals = 2) => v != null ? Number(v).toFixed(decimals) : 'N/A';
  const fmtPct = (v) => v != null ? `${Number(v).toFixed(2)}%` : 'N/A';
  const fmtCr = (v) => v != null ? `₹${Number(v).toLocaleString('en-IN', { maximumFractionDigits: 0 })} Cr` : 'N/A';
  const valColor = (v, goodAbove, badBelow) => {
    if (v == null) return 'var(--text-muted)';
    if (goodAbove !== undefined && v >= goodAbove) return 'var(--success)';
    if (badBelow !== undefined && v <= badBelow) return 'var(--danger)';
    return 'var(--text-primary)';
  };

  const staleness = f.fetched_at
    ? `<span style="font-size:0.75rem;color:var(--text-muted);margin-left:0.5rem;">Last updated: ${new Date(f.fetched_at + 'Z').toLocaleDateString('en-IN')}</span>`
    : '';

  const peerRows = (f.peers || []).slice(0, 5).map(p => `
    <tr>
      <td style="padding:6px 10px;border-bottom:1px solid var(--border-color)">${p.peer_name}</td>
      <td style="padding:6px 10px;border-bottom:1px solid var(--border-color);text-align:right">${fmt(p.peer_pe)}</td>
      <td style="padding:6px 10px;border-bottom:1px solid var(--border-color);text-align:right">${fmt(p.peer_pb)}</td>
      <td style="padding:6px 10px;border-bottom:1px solid var(--border-color);text-align:right">${fmtPct(p.peer_npm_ttm)}</td>
      <td style="padding:6px 10px;border-bottom:1px solid var(--border-color);text-align:right">${fmtCr(p.peer_market_cap)}</td>
    </tr>
  `).join('');

  const annualFin = (f.financials || []).filter(x => x.statement_type === 'Annual').slice(0, 4);
  const finRows = annualFin.map(yr => `
    <tr>
      <td style="padding:6px 10px;border-bottom:1px solid var(--border-color)">${yr.fiscal_year}</td>
      <td style="padding:6px 10px;border-bottom:1px solid var(--border-color);text-align:right">${fmtCr(yr.revenue)}</td>
      <td style="padding:6px 10px;border-bottom:1px solid var(--border-color);text-align:right">${fmtCr(yr.net_income)}</td>
      <td style="padding:6px 10px;border-bottom:1px solid var(--border-color);text-align:right">${fmt(yr.eps_diluted)}</td>
      <td style="padding:6px 10px;border-bottom:1px solid var(--border-color);text-align:right">${fmtCr(yr.total_debt)}</td>
      <td style="padding:6px 10px;border-bottom:1px solid var(--border-color);text-align:right">${fmtCr(yr.free_cash_flow)}</td>
    </tr>
  `).join('');

  return `
    <div class="glass" style="padding: var(--space-lg); margin-bottom: var(--space-lg); border: 1px solid rgba(139,92,246,0.2);">
      <h3 style="margin-bottom: var(--space-md); display: flex; align-items: center; gap: 0.5rem;">
        📊 Fundamentals — ${f.company_name || 'Unknown'} <span style="font-size:0.85rem;color:var(--text-muted);font-weight:400;">(${f.industry || '—'})</span>
        ${staleness}
      </h3>

      <!-- Valuation -->
      <div style="margin-bottom: var(--space-lg);">
        <h4 style="font-size:0.9rem; color: var(--accent); margin-bottom: var(--space-sm);">Valuation</h4>
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: var(--space-md);">
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">P/E Ratio</div><div style="font-size: 1.15rem; font-weight: 600; color: ${valColor(f.pe_ratio, undefined, 0)}">${fmt(f.pe_ratio)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">P/B Ratio</div><div style="font-size: 1.15rem; font-weight: 600;">${fmt(f.pb_ratio)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">EPS (Diluted)</div><div style="font-size: 1.15rem; font-weight: 600; color: ${valColor(f.eps_diluted, 0, 0)}">${fmt(f.eps_diluted)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">Dividend Yield</div><div style="font-size: 1.15rem; font-weight: 600;">${fmtPct(f.dividend_yield)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">Mkt Cap</div><div style="font-size: 1.15rem; font-weight: 600;">${fmtCr(f.market_cap)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">52W Range</div><div style="font-size: 1.15rem; font-weight: 600;">₹${fmt(f.year_low, 0)} — ₹${fmt(f.year_high, 0)}</div></div>
        </div>
      </div>

      <!-- Profitability -->
      <div style="margin-bottom: var(--space-lg);">
        <h4 style="font-size:0.9rem; color: var(--accent); margin-bottom: var(--space-sm);">Profitability</h4>
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: var(--space-md);">
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">Net Profit Margin (TTM)</div><div style="font-size: 1.15rem; font-weight: 600; color: ${valColor(f.net_profit_margin_ttm, 5, 0)}">${fmtPct(f.net_profit_margin_ttm)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">NPM (5Y Avg)</div><div style="font-size: 1.15rem; font-weight: 600;">${fmtPct(f.net_profit_margin_5y_avg)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">Gross Margin (TTM)</div><div style="font-size: 1.15rem; font-weight: 600;">${fmtPct(f.gross_margin_ttm)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">ROE (5Y Avg)</div><div style="font-size: 1.15rem; font-weight: 600; color: ${valColor(f.roe_5y_avg, 15, 5)}">${fmtPct(f.roe_5y_avg)}</div></div>
        </div>
      </div>

      <!-- Growth -->
      <div style="margin-bottom: var(--space-lg);">
        <h4 style="font-size:0.9rem; color: var(--accent); margin-bottom: var(--space-sm);">Growth</h4>
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: var(--space-md);">
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">Revenue Growth (5Y)</div><div style="font-size: 1.15rem; font-weight: 600; color: ${valColor(f.revenue_growth_5y, 10, 0)}">${fmtPct(f.revenue_growth_5y)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">EPS Growth (5Y)</div><div style="font-size: 1.15rem; font-weight: 600; color: ${valColor(f.eps_growth_5y, 10, 0)}">${fmtPct(f.eps_growth_5y)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">Revenue Growth (3Y)</div><div style="font-size: 1.15rem; font-weight: 600; color: ${valColor(f.revenue_growth_3y, 10, 0)}">${fmtPct(f.revenue_growth_3y)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">EPS Growth (3Y)</div><div style="font-size: 1.15rem; font-weight: 600; color: ${valColor(f.eps_growth_3y, 10, 0)}">${fmtPct(f.eps_growth_3y)}</div></div>
        </div>
      </div>

      <!-- Financial Strength -->
      <div style="margin-bottom: var(--space-lg);">
        <h4 style="font-size:0.9rem; color: var(--accent); margin-bottom: var(--space-sm);">Financial Strength</h4>
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: var(--space-md);">
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">Debt/Equity</div><div style="font-size: 1.15rem; font-weight: 600; color: ${valColor(f.debt_to_equity, undefined, 1)}">${fmt(f.debt_to_equity)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">Current Ratio</div><div style="font-size: 1.15rem; font-weight: 600; color: ${valColor(f.current_ratio, 1.5, 1)}">${fmt(f.current_ratio)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">Interest Coverage</div><div style="font-size: 1.15rem; font-weight: 600; color: ${valColor(f.interest_coverage, 3, 1.5)}">${fmt(f.interest_coverage)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">Free Cash Flow</div><div style="font-size: 1.15rem; font-weight: 600; color: ${valColor(f.free_cash_flow, 0, 0)}">${fmtCr(f.free_cash_flow)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">Beta</div><div style="font-size: 1.15rem; font-weight: 600;">${fmt(f.beta)}</div></div>
          <div><div style="color: var(--text-muted); font-size: 0.75rem;">Payout Ratio</div><div style="font-size: 1.15rem; font-weight: 600;">${fmtPct(f.payout_ratio)}</div></div>
        </div>
      </div>

      ${peerRows ? `
      <div style="margin-bottom: var(--space-lg);">
        <h4 style="font-size:0.9rem; color: var(--accent); margin-bottom: var(--space-sm);">Peer Comparison</h4>
        <div style="overflow-x: auto;">
          <table style="width:100%;border-collapse:collapse;font-size:0.85rem;">
            <thead><tr style="border-bottom:2px solid var(--border-color);">
              <th style="padding:8px 10px;text-align:left;">Company</th>
              <th style="padding:8px 10px;text-align:right;">P/E</th>
              <th style="padding:8px 10px;text-align:right;">P/B</th>
              <th style="padding:8px 10px;text-align:right;">NPM (TTM)</th>
              <th style="padding:8px 10px;text-align:right;">Mkt Cap</th>
            </tr></thead>
            <tbody>${peerRows}</tbody>
          </table>
        </div>
      </div>` : ''}

      ${finRows ? `
      <div>
        <h4 style="font-size:0.9rem; color: var(--accent); margin-bottom: var(--space-sm);">Historical Financials (Annual)</h4>
        <div style="overflow-x: auto;">
          <table style="width:100%;border-collapse:collapse;font-size:0.85rem;">
            <thead><tr style="border-bottom:2px solid var(--border-color);">
              <th style="padding:8px 10px;text-align:left;">FY</th>
              <th style="padding:8px 10px;text-align:right;">Revenue</th>
              <th style="padding:8px 10px;text-align:right;">Net Income</th>
              <th style="padding:8px 10px;text-align:right;">EPS</th>
              <th style="padding:8px 10px;text-align:right;">Total Debt</th>
              <th style="padding:8px 10px;text-align:right;">FCF</th>
            </tr></thead>
            <tbody>${finRows}</tbody>
          </table>
        </div>
      </div>` : ''}
    </div>
  `;
}

function renderPortfolio(data) {
  const { holdings, summary } = data;

  // Update summary cards
  document.getElementById('investedAmount').textContent = formatCurrency(summary.totalInvested);
  document.getElementById('currentValue').textContent = formatCurrency(summary.currentValue);

  const plElement = document.getElementById('totalPL');
  plElement.textContent = formatCurrency(summary.totalProfitLoss);
  plElement.className = `card-value ${summary.totalProfitLoss >= 0 ? 'positive' : 'negative'}`;

  // Calculate today's change
  let todayChange = 0;
  let todayChangePercent = 0;
  holdings.forEach(h => {
    if (h.changePercent) todayChangePercent += h.changePercent;
  });
  todayChangePercent = todayChangePercent / holdings.length;

  const todayElement = document.getElementById('todayChange');
  todayElement.textContent = `${todayChangePercent >= 0 ? '+' : ''}${todayChangePercent.toFixed(2)}%`;
  todayElement.className = `card-value ${todayChangePercent >= 0 ? 'positive' : 'negative'}`;

  // Render holdings table
  const tbody = document.getElementById('holdingsBody');
  tbody.innerHTML = holdings.map(stock => `
    <tr>
      <td>
        <div class="stock-name">
          <span class="stock-symbol">${stock.displaySymbol}</span>
          <span class="stock-full-name">${stock.name}</span>
        </div>
      </td>
      <td>
        <div>${stock.quantity}</div>
        <div style="font-size: 0.85rem; color: var(--text-muted);">${formatCurrency(stock.avgPrice)}</div>
      </td>
      <td>
        <div>${formatCurrency(stock.price)}</div>
        <div style="font-size: 0.85rem;" class="${stock.changePercent >= 0 ? 'change-positive' : 'change-negative'}">
          ${stock.changePercent >= 0 ? '+' : ''}${stock.changePercent.toFixed(2)}%
        </div>
      </td>
      <td>${formatCurrency(stock.invested)}</td>
      <td>${formatCurrency(stock.currentValue)}</td>
      <td>
        <div class="price-change ${stock.profitLoss >= 0 ? 'change-positive' : 'change-negative'}">
          ${formatCurrency(stock.profitLoss)}
        </div>
        <div style="font-size: 0.85rem;" class="${stock.profitLossPercent >= 0 ? 'change-positive' : 'change-negative'}">
           ${stock.profitLossPercent >= 0 ? '+' : ''}${stock.profitLossPercent.toFixed(2)}%
        </div>
      </td>
      <td>
        <button class="action-btn" onclick="viewAnalysis('${stock.displaySymbol}')">
          Analyze
        </button>
      </td>
    </tr>
  `).join('');
}

function renderRangeBar(current, low, high) {
  if (!low || !high || low === high) return '';
  const percent = ((current - low) / (high - low)) * 100;
  return `
    <div class="range-bar">
      <div class="range-fill" style="width: ${Math.min(100, Math.max(0, percent))}%"></div>
      <div class="range-marker" style="left: ${Math.min(100, Math.max(0, percent))}%"></div>
    </div>
  `;
}

// =============================================
// Charts
// =============================================

function renderCharts(data) {
  renderSectorChart(data.holdings);
  renderPerformersChart(data.holdings);
}

function renderSectorChart(holdings) {
  const ctx = document.getElementById('sectorChart');
  if (!ctx) return;

  // Group by sector
  const sectors = {};
  holdings.forEach(h => {
    if (!sectors[h.sector]) sectors[h.sector] = 0;
    sectors[h.sector]++;
  });

  // Destroy existing chart
  if (charts.sector) charts.sector.destroy();

  charts.sector = new Chart(ctx, {
    type: 'doughnut',
    data: {
      labels: Object.keys(sectors),
      datasets: [{
        data: Object.values(sectors),
        backgroundColor: [
          '#6366f1', '#8b5cf6', '#a855f7', '#d946ef',
          '#ec4899', '#f43f5e', '#f97316', '#eab308',
          '#22c55e', '#14b8a6', '#06b6d4', '#3b82f6'
        ],
        borderWidth: 0
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: {
          position: 'right',
          labels: {
            color: '#94a3b8',
            font: { family: 'Inter', size: 11 },
            padding: 15
          }
        }
      }
    }
  });
}

function renderPerformersChart(holdings) {
  const ctx = document.getElementById('performersChart');
  if (!ctx) return;

  // Sort by change percent
  const sorted = [...holdings].sort((a, b) => b.changePercent - a.changePercent);
  const top5 = sorted.slice(0, 5);

  // Destroy existing chart
  if (charts.performers) charts.performers.destroy();

  charts.performers = new Chart(ctx, {
    type: 'bar',
    data: {
      labels: top5.map(h => h.displaySymbol),
      datasets: [{
        label: 'Change %',
        data: top5.map(h => h.changePercent),
        backgroundColor: top5.map(h => h.changePercent >= 0 ? '#10b981' : '#ef4444'),
        borderRadius: 4
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      indexAxis: 'y',
      plugins: {
        legend: { display: false }
      },
      scales: {
        x: {
          grid: { color: 'rgba(255,255,255,0.05)' },
          ticks: { color: '#94a3b8' }
        },
        y: {
          grid: { display: false },
          ticks: { color: '#f1f5f9' }
        }
      }
    }
  });
}

// =============================================
// Technical Analysis
// =============================================

function populateStockSelectors(holdings) {
  const selectors = [
    document.getElementById('analysisStockSelect'),
    document.getElementById('alertStock')
  ];

  selectors.forEach(select => {
    if (!select) return;
    const currentValue = select.value;
    select.innerHTML = '<option value="">Select a stock...</option>';
    holdings.forEach(h => {
      const option = document.createElement('option');
      option.value = h.displaySymbol;
      option.textContent = `${h.displaySymbol} - ${h.name}`;
      select.appendChild(option);
    });
    select.value = currentValue;
  });

  // Add change listener
  const analysisSelect = document.getElementById('analysisStockSelect');
  if (analysisSelect) {
    analysisSelect.addEventListener('change', () => {
      if (analysisSelect.value) loadAnalysis(analysisSelect.value);
    });
  }
}

async function loadAnalysis(symbol) {
  const container = document.getElementById('analysisContent');
  container.innerHTML = '<div class="loading-spinner"></div>';

  try {
    const [technicalRes, riskRes, fundRes, analystRes, shareholdingRes, momentumRes, bulkDealsRes] = await Promise.all([
      fetch(`${API_BASE}/analysis/technicals/${symbol}`),
      fetch(`${API_BASE}/analysis/risk/${symbol}`),
      fetch(`${API_BASE}/fundamentals/${symbol}`).catch(() => null),
      fetch(`${API_BASE}/fundamentals/${symbol}/analyst`).catch(() => null),
      fetch(`${API_BASE}/fundamentals/${symbol}/shareholding`).catch(() => null),
      fetch(`${API_BASE}/sectors/momentum`).catch(() => null),
      fetch(`${API_BASE}/bulk-deals/${symbol}`).catch(() => null)
    ]);

    const technical = await technicalRes.json();
    const risk = await riskRes.json();
    const fundamentals = fundRes && fundRes.ok ? await fundRes.json() : null;
    const analystRatings = analystRes && analystRes.ok ? await analystRes.json() : null;
    const shareholding = shareholdingRes && shareholdingRes.ok ? await shareholdingRes.json() : null;
    const momentum = momentumRes && momentumRes.ok ? await momentumRes.json() : null;
    const bulkDealsData = bulkDealsRes && bulkDealsRes.ok ? await bulkDealsRes.json() : null;

    renderAnalysis(technical, risk, fundamentals, analystRatings, shareholding, momentum, bulkDealsData);

  } catch (error) {
    console.error('Error loading analysis:', error);
    container.innerHTML = '<div class="empty-state glass"><p>Failed to load analysis</p></div>';
  }
}

function renderAnalysis(technical, risk, fundamentals, analystRatings, shareholding, momentumData, bulkDealsData) {
  const container = document.getElementById('analysisContent');
  const { signals, indicators } = technical.analysis.signals;
  const cmp = technical.analysis.cmp;

  // ── Fundamentals card ─────────────────────────────────
  const fundamentalsHtml = fundamentals ? renderFundamentalsCard(fundamentals) : '';

  // Sector Momentum Badge
  let sectorBadgeHtml = '';
  if (momentumData && fundamentals && fundamentals.industry) {
    const sectorInfo = momentumData.find(m => m.industry === fundamentals.industry);
    if (sectorInfo) {
      const score = sectorInfo.momentum_score;
      const isBullish = score > 1;
      const isBearish = score < -1;
      const bColor = isBullish ? '#10b981' : isBearish ? '#ef4444' : '#f59e0b';
      const bText = isBullish ? 'Bullish' : isBearish ? 'Bearish' : 'Neutral';

      sectorBadgeHtml = `
        <div style="margin-top: 1rem; padding: 0.8rem; background: var(--bg-tertiary); border-radius: 8px; display: inline-flex; align-items: center; gap: 0.8rem; border: 1px solid ${bColor}44;">
          <div style="font-size: 0.75rem; color: var(--text-muted); text-transform: uppercase;">Sector Momentum (${fundamentals.industry})</div>
          <div style="font-size: 0.9rem; font-weight: 700; color: ${bColor};">${score > 0 ? '+' : ''}${score.toFixed(2)}% (${bText})</div>
        </div>
      `;
    }
  }

  container.innerHTML = `
    <div class="glass" style="padding: var(--space-lg); margin-bottom: var(--space-lg);">
      <h3 style="margin-bottom: var(--space-md);">Trading Signals - ${technical.symbol} , CMP - ₹${cmp?.toLocaleString('en-IN')}</h3>
      <div class="signal-cards">
        ${signals.map(s => `
          <div class="signal-card glass">
            <div class="signal-type">${s.type}</div>
            <div class="signal-value ${s.signal.toLowerCase().includes('bull') ? 'bullish' :
      s.signal.toLowerCase().includes('bear') ? 'bearish' : 'neutral'}">
              ${s.signal}
            </div>
            <div class="signal-description">${s.description}</div>
          </div>
        `).join('')}
      </div>
      ${sectorBadgeHtml}
    </div>
    
    <div class="glass" style="padding: var(--space-lg); margin-bottom: var(--space-lg);">
      <h3 style="margin-bottom: var(--space-md);">Technical Indicators</h3>
      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: var(--space-md);">
        <div>
          <div style="color: var(--text-muted); font-size: 0.8rem;">RSI (14)</div>
          <div style="font-size: 1.25rem; font-weight: 600; color: ${indicators.rsi < 30 ? 'var(--success)' : indicators.rsi > 70 ? 'var(--danger)' : 'var(--text-primary)'
    }">${indicators.rsi?.toFixed(2) || 'N/A'}</div>
        </div>
        <div>
          <div style="color: var(--text-muted); font-size: 0.8rem;">MACD Histogram</div>
          <div style="font-size: 1.25rem; font-weight: 600; color: ${indicators.macd?.histogram > 0 ? 'var(--success)' : 'var(--danger)'
    }">${indicators.macd?.histogram?.toFixed(4) || 'N/A'}</div>
        </div>
        <div>
          <div style="color: var(--text-muted); font-size: 0.8rem;">SMA 20</div>
          <div style="font-size: 1.25rem; font-weight: 600;">₹${indicators.sma20?.toFixed(2) || 'N/A'}</div>
        </div>
        <div>
          <div style="color: var(--text-muted); font-size: 0.8rem;">SMA 50</div>
          <div style="font-size: 1.25rem; font-weight: 600;">₹${indicators.sma50?.toFixed(2) || 'N/A'}</div>
        </div>
      </div>
    </div>

    ${analystRatings ? renderAnalystConsensus(analystRatings) : ''}
    ${shareholding && shareholding.length > 0 ? renderShareholdingPattern(shareholding) : ''}
    ${bulkDealsData && bulkDealsData.deals && bulkDealsData.deals.length > 0 ? renderBulkDeals(bulkDealsData.deals) : ''}
    ${fundamentalsHtml}
    
    
    ${risk.risk ? `
    <div class="glass" style="padding: var(--space-lg);">
      <h3 style="margin-bottom: var(--space-md);">Risk Metrics</h3>
      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: var(--space-lg);">
        <div>
          <div style="color: var(--text-muted); font-size: 0.8rem;">Beta (vs NIFTY 50)</div>
          <div style="font-size: 1.25rem; font-weight: 600;">${risk.risk.beta?.value?.toFixed(2) || 'N/A'}</div>
          <div style="font-size: 0.8rem; color: var(--text-secondary);">${risk.risk.beta?.interpretation || ''}</div>
        </div>
        <div>
          <div style="color: var(--text-muted); font-size: 0.8rem;">Annualized Volatility</div>
          <div style="font-size: 1.25rem; font-weight: 600;">${risk.risk.volatility?.annualized?.toFixed(1)}%</div>
        </div>
        <div>
          <div style="color: var(--text-muted); font-size: 0.8rem;">Sharpe Ratio</div>
          <div style="font-size: 1.25rem; font-weight: 600;">${risk.risk.sharpeRatio?.value?.toFixed(2) || 'N/A'}</div>
          <div style="font-size: 0.8rem; color: var(--text-secondary);">${risk.risk.sharpeRatio?.interpretation || ''}</div>
        </div>
        <div>
          <div style="color: var(--text-muted); font-size: 0.8rem;">Max Drawdown</div>
          <div style="font-size: 1.25rem; font-weight: 600; color: var(--danger);">${risk.risk.maxDrawdown?.percent}%</div>
        </div>
        <div>
          <div style="color: var(--text-muted); font-size: 0.8rem;">Value at Risk (95%)</div>
          <div style="font-size: 1.25rem; font-weight: 600;">${risk.risk.valueAtRisk?.varPercent}%</div>
          <div style="font-size: 0.8rem; color: var(--text-secondary);">${risk.risk.valueAtRisk?.description || ''}</div>
        </div>
      </div>
    </div>
    ` : ''}
  `;


}


// =============================================
// New Component Renderers
// =============================================

function renderAnalystConsensus(data) {
  if (!data || !data.total_analysts) return '';

  const total = data.total_analysts;
  const metrics = [
    { label: 'Strong Buy', value: data.strong_buy, color: '#02552E' },
    { label: 'Buy', value: data.buy, color: '#06AA5A' },
    { label: 'Hold', value: data.hold, color: '#898989' },
    { label: 'Sell', value: data.sell, color: '#FF0000' },
    { label: 'Strong Sell', value: data.strong_sell, color: '#B40000' }
  ];

  const segments = metrics.map(m => {
    if (m.value === 0) return '';
    const pct = (m.value / total * 100).toFixed(1);
    return `<div style="width: ${pct}%; background: ${m.color}; height: 100%;" title="${m.label}: ${m.value} (${pct}%)"></div>`;
  }).join('');

  const legend = metrics.map(m => `
    <div style="text-align: center; flex: 1;">
      <div style="font-size: 1.2rem; font-weight: 700; color: ${m.color};">${m.value}</div>
      <div style="font-size: 0.7rem; color: var(--text-muted); text-transform: uppercase;">${m.label}</div>
    </div>
  `).join('');

  return `
    <div class="glass" style="padding: var(--space-lg); margin-bottom: var(--space-lg);">
      <div style="display: flex; justify-content: space-between; align-items: flex-end; margin-bottom: var(--space-md);">
        <h3 style="margin: 0;">Analyst Consensus</h3>
        ${data.mean_rating ? `<div style="font-size: 0.85rem; color: var(--text-muted);">Mean Rating: <strong>${data.mean_rating.toFixed(2)}</strong> (1=Strong Buy, 5=Strong Sell)</div>` : ''}
      </div>
      
      <div style="display: flex; height: 12px; border-radius: 6px; overflow: hidden; margin-bottom: 1rem; background: var(--bg-tertiary);">
        ${segments}
      </div>
      
      <div style="display: flex; justify-content: space-between; gap: 0.5rem;">
        ${legend}
      </div>
      
      ${data.risk_category ? `
        <div style="margin-top: 1rem; padding-top: 1rem; border-top: 1px solid var(--border-color); display: flex; justify-content: space-between; align-items: center;">
          <span style="font-size: 0.8rem; color: var(--text-muted);">Risk Meter Category</span>
          <span style="font-size: 0.85rem; font-weight: 600; padding: 4px 10px; background: var(--bg-tertiary); border-radius: 12px;">${data.risk_category}</span>
        </div>
      ` : ''}
    </div>
  `;
}

function renderShareholdingPattern(data) {
  if (!data || data.length === 0) return '';

  // Group by holding_date to find the latest quarter
  const dates = [...new Set(data.map(d => d.holding_date))].sort().reverse();
  const latestDate = dates[0];

  if (!latestDate) return '';
  const latestData = data.filter(d => d.holding_date === latestDate);

  return `
    <div class="glass" style="padding: var(--space-lg); margin-bottom: var(--space-lg);">
      <div style="display: flex; justify-content: space-between; align-items: flex-end; margin-bottom: var(--space-md);">
        <h3 style="margin: 0;">Shareholding Pattern</h3>
        <div style="font-size: 0.8rem; color: var(--text-muted);">As of ${latestDate}</div>
      </div>
      
      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: var(--space-md);">
        ${latestData.map(d => `
          <div style="padding: 1rem; background: var(--bg-secondary); border-radius: 8px; border: 1px solid var(--border-color);">
            <div style="color: var(--text-muted); font-size: 0.8rem; margin-bottom: 0.3rem;">${d.category}</div>
            <div style="font-size: 1.5rem; font-weight: 700;">${d.percentage}%</div>
          </div>
        `).join('')}
      </div>
    </div>
  `;
}

function renderBulkDeals(deals) {
  if (!deals || deals.length === 0) return '';

  const typeColor = (t) => {
    const upper = (t || '').toUpperCase();
    if (upper === 'BUY') return 'var(--success)';
    if (upper === 'SELL') return 'var(--danger)';
    return 'var(--text-secondary)';
  };
  const dealBadge = (d) => d === 'BULK' ? '#f59e0b' : '#8b5cf6';

  return `
    <div class="glass" style="padding: var(--space-lg); margin-bottom: var(--space-lg);">
      <h3 style="margin-bottom: var(--space-md);">Bulk &amp; Block Deals</h3>
      <div style="overflow-x: auto;">
        <table style="width: 100%; border-collapse: collapse; font-size: 0.85rem;">
          <thead>
            <tr style="color: var(--text-muted); border-bottom: 1px solid var(--border-color);">
              <th style="text-align: left; padding: 0.5rem 0.75rem;">Date</th>
              <th style="text-align: left; padding: 0.5rem 0.75rem;">Type</th>
              <th style="text-align: left; padding: 0.5rem 0.75rem;">Client</th>
              <th style="text-align: center; padding: 0.5rem 0.75rem;">B/S</th>
              <th style="text-align: right; padding: 0.5rem 0.75rem;">Qty</th>
              <th style="text-align: right; padding: 0.5rem 0.75rem;">Price (₹)</th>
            </tr>
          </thead>
          <tbody>
            ${deals.map(d => `
              <tr style="border-bottom: 1px solid var(--border-color)22;">
                <td style="padding: 0.5rem 0.75rem; color: var(--text-secondary);">${d.date}</td>
                <td style="padding: 0.5rem 0.75rem;">
                  <span style="font-size: 0.7rem; font-weight: 700; padding: 2px 6px; border-radius: 4px; background: ${dealBadge(d.deal_type)}22; color: ${dealBadge(d.deal_type)};">
                    ${d.deal_type}
                  </span>
                </td>
                <td style="padding: 0.5rem 0.75rem; max-width: 200px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" title="${d.client_name}">${d.client_name || '—'}</td>
                <td style="padding: 0.5rem 0.75rem; text-align: center; font-weight: 700; color: ${typeColor(d.trade_type)};">${d.trade_type || '—'}</td>
                <td style="padding: 0.5rem 0.75rem; text-align: right;">${d.quantity ? Number(d.quantity).toLocaleString('en-IN') : '—'}</td>
                <td style="padding: 0.5rem 0.75rem; text-align: right;">₹${d.price ? Number(d.price).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : '—'}</td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

function viewAnalysis(symbol) {
  // Switch to analysis tab
  document.querySelectorAll('.nav-link').forEach(l => l.classList.remove('active'));
  document.querySelector('[data-section="analysis"]').classList.add('active');
  document.querySelectorAll('.section').forEach(s => s.classList.remove('active'));
  document.getElementById('analysis').classList.add('active');

  // Load analysis
  document.getElementById('analysisStockSelect').value = symbol;
  loadAnalysis(symbol);
}

// =============================================
// Correlation
// =============================================

async function loadCorrelationData() {
  try {
    const [diversification, highCorr, matrixData] = await Promise.all([
      fetch(`${API_BASE}/analysis/diversification`).then(r => r.json()),
      fetch(`${API_BASE}/analysis/high-correlations`).then(r => r.json()),
      fetch(`${API_BASE}/analysis/correlation`).then(r => r.json())
    ]);

    renderDiversification(diversification);
    renderHighCorrelations(highCorr);
    renderCorrelationMatrix(matrixData);

  } catch (error) {
    console.error('Error loading correlation data:', error);
  }
}

function renderDiversification(data) {
  const container = document.getElementById('diversificationCard');
  const levelClass = data.diversificationLevel.toLowerCase();

  container.innerHTML = `
    <div class="diversification-level">
      <span class="level-badge ${levelClass}">${data.diversificationLevel}</span>
      <span>Portfolio Diversification</span>
    </div>
    <p style="color: var(--text-secondary); margin-bottom: var(--space-md);">${data.recommendation}</p>
    <div style="display: flex; gap: var(--space-xl);">
      <div>
        <div style="color: var(--text-muted); font-size: 0.8rem;">Avg Correlation</div>
        <div style="font-size: 1.5rem; font-weight: 600;">${data.averageCorrelation.toFixed(2)}</div>
      </div>
      <div>
        <div style="color: var(--text-muted); font-size: 0.8rem;">Period</div>
        <div style="font-size: 1.5rem; font-weight: 600;">${data.period}</div>
      </div>
    </div>
  `;
}

function renderHighCorrelations(data) {
  const container = document.getElementById('highCorrelations');

  if (data.pairs.length === 0) {
    container.innerHTML = `
      <h3>Highly Correlated Pairs</h3>
      <div class="empty-state">
        <span class="empty-icon">✅</span>
        <p>No highly correlated pairs found</p>
        <p class="empty-hint">Your portfolio is well diversified!</p>
      </div>
    `;
    return;
  }

  container.innerHTML = `
    <h3>Highly Correlated Pairs (|r| >= ${data.threshold})</h3>
    ${data.pairs.map(pair => `
      <div class="correlation-pair">
        <div class="pair-stocks">
          ${pair.stockA.displaySymbol} ↔ ${pair.stockB.displaySymbol}
        </div>
        <div>
          <span class="pair-value ${pair.correlation > 0 ? 'positive' : 'negative'}">
            ${pair.correlation.toFixed(2)}
          </span>
        </div>
      </div>
    `).join('')}
  `;
}

function renderCorrelationMatrix(data) {
  const container = document.getElementById('correlationMatrix');

  if (!data || !data.matrix || data.matrix.length === 0) {
    container.innerHTML = '<h3>Correlation Matrix</h3><p>No data available to calculate correlations.</p>';
    return;
  }

  let html = `
    <h3>Correlation Matrix</h3>
    <div style="overflow-x: auto; margin-top: var(--space-md);">
      <table class="data-table" style="font-size: 0.85rem; text-align: center;">
        <thead>
          <tr>
            <th style="text-align: left;">Stock</th>`;

  // Headers
  data.symbols.forEach(s => {
    html += `<th>${s.displaySymbol || s.symbol}</th>`;
  });
  html += '</tr></thead><tbody>';

  // Rows
  data.matrix.forEach(row => {
    html += `<tr><td style="text-align: left;"><strong>${row.displaySymbol || row.symbol}</strong></td>`;
    data.symbols.forEach(col => {
      const val = row.correlations[col.symbol];
      if (val === null || val === undefined) {
        html += `<td>-</td>`;
      } else if (col.symbol === row.symbol) {
        html += `<td style="color: var(--text-muted);">-</td>`;
      } else {
        const opacity = Math.abs(val);
        // Conditional background colors for correlation strength
        const bgColor = val > 0 ? `rgba(16, 185, 129, ${opacity * 0.7})` : `rgba(239, 68, 68, ${opacity * 0.7})`;
        html += `<td style="background-color: ${bgColor}; color: ${opacity > 0.5 ? '#fff' : 'inherit'}; border-radius: 4px;">
                    ${val.toFixed(2)}
                  </td>`;
      }
    });
    html += '</tr>';
  });

  html += '</tbody></table></div>';
  container.innerHTML = html;
}

// =============================================
// Alerts
// =============================================

function initModals() {
  const alertModal = document.getElementById('alertModal');
  const newAlertBtn = document.getElementById('newAlertBtn');
  const closeBtn = document.getElementById('closeAlertModal');
  const cancelBtn = document.getElementById('cancelAlert');
  const alertForm = document.getElementById('alertForm');

  newAlertBtn?.addEventListener('click', () => alertModal.classList.add('active'));
  closeBtn?.addEventListener('click', () => alertModal.classList.remove('active'));
  cancelBtn?.addEventListener('click', () => alertModal.classList.remove('active'));

  alertModal?.addEventListener('click', (e) => {
    if (e.target === alertModal) alertModal.classList.remove('active');
  });

  alertForm?.addEventListener('submit', async (e) => {
    e.preventDefault();

    const symbol = document.getElementById('alertStock').value;
    const direction = document.getElementById('alertDirection').value;
    const threshold = parseFloat(document.getElementById('alertThreshold').value);

    try {
      const response = await fetch(`${API_BASE}/alerts`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ symbol, direction, threshold })
      });

      if (response.ok) {
        showToast('Alert created successfully', 'success');
        alertModal.classList.remove('active');
        alertForm.reset();
        loadAlerts();
      } else {
        throw new Error('Failed to create alert');
      }
    } catch (error) {
      showToast('Failed to create alert', 'error');
    }
  });
}

async function loadAlerts() {
  try {
    const response = await fetch(`${API_BASE}/alerts`);
    const data = await response.json();
    renderAlerts(data.alerts);
  } catch (error) {
    console.error('Error loading alerts:', error);
  }
}

function renderAlerts(alerts) {
  const container = document.getElementById('alertsList');

  if (alerts.length === 0) {
    container.innerHTML = `
      <div class="empty-state">
        <span class="empty-icon">🔔</span>
        <p>No active alerts</p>
        <p class="empty-hint">Create alerts to get notified when stock prices hit your targets</p>
      </div>
    `;
    return;
  }

  container.innerHTML = alerts.map(alert => `
    <div class="alert-item">
      <div class="alert-info">
        <span class="alert-stock">${alert.symbol}</span>
        <span class="alert-condition">
          Price goes ${alert.direction} ₹${alert.threshold}
        </span>
      </div>
      <button class="alert-delete" onclick="deleteAlert(${alert.id})">🗑️</button>
    </div>
  `).join('');
}

async function deleteAlert(id) {
  try {
    await fetch(`${API_BASE}/alerts/${id}`, { method: 'DELETE' });
    showToast('Alert deleted', 'success');
    loadAlerts();
  } catch (error) {
    showToast('Failed to delete alert', 'error');
  }
}

// =============================================
// Market Status
// =============================================

function checkMarketStatus() {
  const now = new Date();
  const ist = new Date(now.toLocaleString('en-US', { timeZone: 'Asia/Kolkata' }));
  const day = ist.getDay();
  const hours = ist.getHours();
  const minutes = ist.getMinutes();
  const time = hours * 60 + minutes;

  const marketOpen = 9 * 60 + 15;
  const marketClose = 15 * 60 + 30;

  const isOpen = day >= 1 && day <= 5 && time >= marketOpen && time <= marketClose;

  const statusEl = document.getElementById('marketStatus');
  statusEl.className = `market-status ${isOpen ? 'open' : 'closed'}`;
  statusEl.querySelector('.status-text').textContent = isOpen ? 'Market Open' : 'Market Closed';
}

// =============================================
// Utilities
// =============================================

// =============================================
// Daily Market Movers (F&O winners / losers)
// =============================================

async function loadMarketMovers() {
  try {
    const res = await fetch(`${API_BASE}/market/movers?limit=5`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    renderMovers('gainersBody', data.gainers);
    renderMovers('losersBody', data.losers);
    const meta = document.getElementById('moversMeta');
    if (meta) {
      const when = new Date(data.asOf).toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit' });
      const scanned = data.universe ? ` · ${data.universe} F&O stocks scanned` : '';
      meta.textContent = `Biggest ${data.segment || 'NSE equity'} winners & losers${scanned} · as of ${when} IST`;
    }
  } catch (err) {
    console.error('Market movers load failed:', err);
    const msg = `<tr><td colspan="5" style="text-align:center;color:var(--text-muted);padding:1.2rem;">Unavailable</td></tr>`;
    ['gainersBody', 'losersBody'].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.innerHTML = msg;
    });
    const meta = document.getElementById('moversMeta');
    if (meta) meta.textContent = 'Market movers unavailable';
  }
}

async function loadIVCollection() {
  try {
    const res = await fetch(`${API_BASE}/iv-collection`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const d = await res.json();
    const pct = Math.min((d.nDays / d.gateDays) * 100, 100);
    const bar = document.getElementById('ivProgressBar');
    if (bar) bar.style.width = `${pct.toFixed(0)}%`;
    const label = document.getElementById('ivProgressLabel');
    if (label) label.textContent = `${d.nDays} / ${d.gateDays}`;

    const latest = d.series && d.series.length ? d.series[d.series.length - 1] : null;
    const meta = document.getElementById('ivMeta');
    if (meta) {
      meta.textContent = latest
        ? `NIFTY ~30-DTE chain · last snapshot ${latest.date} (${latest.nStrikes} strikes)`
        : 'No snapshots yet — press Force Sync during market hours to start collecting';
    }
    if (latest) {
      const atm = document.getElementById('ivAtm');
      if (atm) atm.textContent = latest.atmIv != null ? latest.atmIv.toFixed(2) : '–';
      const skew = document.getElementById('ivSkew');
      if (skew) {
        skew.textContent = latest.rr25Skew != null
          ? `${latest.rr25Skew >= 0 ? '+' : ''}${latest.rr25Skew.toFixed(2)}` : '–';
        skew.title = 'Put IV at 25Δ minus call IV at 25Δ — positive = downside protection bid up';
      }
      const exp = document.getElementById('ivExpiry');
      if (exp) exp.textContent = latest.expiry || '–';
      const dte = document.getElementById('ivDte');
      if (dte) dte.textContent = latest.dte != null ? `${latest.dte} days to expiry` : '';
    }
  } catch (err) {
    console.error('IV collection load failed:', err);
    const meta = document.getElementById('ivMeta');
    if (meta) meta.textContent = 'IV collection status unavailable';
  }
}

async function loadPaperBook() {
  try {
    const res = await fetch(`${API_BASE}/paper-condor`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const book = await res.json();
    const tbody = document.getElementById('paperBookBody');
    const totalEl = document.getElementById('paperPnlTotal');
    if (totalEl) {
      const t = book.settledPnlRupees || 0;
      totalEl.textContent = book.positions.some(p => p.status === 'SETTLED')
        ? `Settled P&L: ${t >= 0 ? '+' : ''}₹${t.toLocaleString('en-IN')}` : '';
      totalEl.style.color = t >= 0 ? '#10b981' : '#ef4444';
    }
    if (!tbody) return;
    if (!book.positions.length) {
      tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:1rem;">No paper positions yet — open one to start learning the mechanics</td></tr>`;
      return;
    }
    tbody.innerHTML = book.positions.map(p => {
      const structure = `${p.long_put_strike} / ${p.short_put_strike} / ${p.short_call_strike} / ${p.long_call_strike}`;
      const pnl = p.status === 'SETTLED'
        ? `<span style="color:${p.pnl_rupees >= 0 ? '#10b981' : '#ef4444'};font-weight:600;">${p.pnl_rupees >= 0 ? '+' : ''}₹${Number(p.pnl_rupees).toLocaleString('en-IN')}</span>`
        : '<span style="color:var(--text-muted);">open</span>';
      const status = p.status === 'SETTLED'
        ? `SETTLED @ ${Number(p.settle_spot).toFixed(0)}`
        : `OPEN`;
      return `
        <tr>
          <td>${p.opened_date}</td>
          <td>${p.expiry}</td>
          <td style="font-family:monospace;">${structure}</td>
          <td style="color:#10b981;">+₹${Number(p.credit_rupees).toLocaleString('en-IN')}</td>
          <td style="color:var(--text-muted);">−₹${Number(p.max_loss_rupees).toLocaleString('en-IN')}</td>
          <td style="font-size:0.78rem;">${status}</td>
          <td>${pnl}</td>
        </tr>`;
    }).join('');
  } catch (err) {
    console.error('Paper book load failed:', err);
  }
}

async function openPaperCondor() {
  const btn = document.getElementById('openCondorBtn');
  try {
    btn.disabled = true;
    btn.textContent = 'Opening…';
    const res = await fetch(`${API_BASE}/paper-condor/open`, { method: 'POST' });
    const d = await res.json();
    if (d.ok) {
      showToast(`Paper condor opened for ${d.expiry}: credit ₹${d.creditRupees.toLocaleString('en-IN')}, max loss ₹${d.maxLossRupees.toLocaleString('en-IN')}`, 'success');
      loadPaperBook();
    } else {
      showToast(`Could not open: ${d.error}`, 'warning');
    }
  } catch (err) {
    console.error('Open paper condor failed:', err);
    showToast('Failed to open paper condor', 'error');
  } finally {
    btn.disabled = false;
    btn.innerHTML = '📓 Open paper condor';
  }
}

function renderMovers(bodyId, rows) {
  const tbody = document.getElementById(bodyId);
  if (!tbody) return;
  if (!rows || rows.length === 0) {
    tbody.innerHTML = `<tr><td colspan="5" style="text-align:center;color:var(--text-muted);padding:1.2rem;">No data</td></tr>`;
    return;
  }
  tbody.innerHTML = rows.map(r => {
    const cls = r.percentChange >= 0 ? 'change-positive' : 'change-negative';
    const sign = r.percentChange >= 0 ? '+' : '';
    return `
      <tr>
        <td><span class="stock-symbol">${r.symbol}</span></td>
        <td style="font-size:0.82rem;color:var(--text-muted);">${r.sector || '—'}</td>
        <td>${formatCurrency(r.ltp)}</td>
        <td class="${cls}" style="font-size:0.85rem;">${sign}${(r.netChange ?? 0).toFixed(2)}</td>
        <td class="${cls}">${sign}${(r.percentChange ?? 0).toFixed(2)}%</td>
      </tr>`;
  }).join('');
}

function formatCurrency(amount) {
  if (amount === null || amount === undefined) return '₹0';
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    minimumFractionDigits: 0,
    maximumFractionDigits: 2
  }).format(amount);
}

function updateLastUpdated() {
  document.getElementById('lastUpdated').textContent = new Date().toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata'
  });
}

function showToast(message, type = 'info') {
  const container = document.getElementById('toastContainer');
  const toast = document.createElement('div');
  toast.className = `toast ${type}`;
  toast.textContent = message;
  container.appendChild(toast);

  // Warnings carry table lists the user should actually read
  setTimeout(() => toast.remove(), type === 'warning' ? 8000 : 3000);
}

// Make functions available globally
window.viewAnalysis = viewAnalysis;
window.deleteAlert = deleteAlert;
