/**
 * Move Signal page: scored exchange filings from GET /api/move-signal/filings,
 * and results due in the next 3 trading days from GET /api/move-signal/results-soon.
 * Read-only. All filing and model text is inserted as text, never as HTML.
 */
(function () {
  'use strict';

  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const SOON_FOLD = 12;      // more NIFTY 500 names than this on one day fold into a "show" list
  const RATINGS = ['high', 'medium', 'low'];
  const RATING_RANK = { high: 0, medium: 1, low: 2 };
  const DIRECTION = {
    up: { text: '▲ Good news', cls: 'dir-up' },
    down: { text: '▼ Bad news', cls: 'dir-down' },
    unclear: { text: '• Unclear', cls: 'dir-unclear' },
  };
  const FLAGS = {
    quote_edited: 'Quote lightly edited',
    quote_not_in_text: 'Quote not found in filing',
    no_quote: 'No quote',
    reason_over_20_words: 'Long reason',
    cut_off_at_token_limit: 'Answer cut off',
    unparseable: 'Unusable answer',
    bad_materiality: 'Unusable rating',
    bad_direction: 'Unusable direction',
  };

  const state = { data: null, rating: 'all', day: 'all', mineOnly: false, query: '', sort: 'newest', resultsSoon: new Map() };
  const $ = (id) => document.getElementById(id);

  function el(tag, props, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value == null || value === false) continue;
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value);
    }
    for (const child of children.flat()) {
      if (child == null || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function fmtDay(day) {
    if (!day) return '';
    const [, m, d] = day.split('-');
    return `${Number(d)} ${MONTHS[Number(m) - 1]}`;
  }

  function fmtWeekday(day) {
    return `${WEEKDAYS[new Date(`${day}T00:00:00Z`).getUTCDay()]} ${fmtDay(day)}`;
  }

  function fmtScored(iso) {
    if (!iso) return '—';
    return `${fmtDay(iso.slice(0, 10))}, ${iso.slice(11, 16)}`;
  }

  /** "Infosys Limited has informed the Exchange about X" -> "X" (full text kept as a tooltip). */
  function shortHeadline(headline) {
    if (!headline) return '';
    const s = headline.replace(/^.*?has (informed|submitted)( to)? the Exchange (about|regarding|that|of|for)?\s*/i, '');
    return s ? s.charAt(0).toUpperCase() + s.slice(1) : headline;
  }

  function isMine(f) {
    return f.scope.includes('holding') || f.scope.includes('watchlist');
  }

  function matchesFilters(f, { ignoreRating = false } = {}) {
    if (!ignoreRating && state.rating !== 'all' && f.materiality !== state.rating) return false;
    if (state.day !== 'all' && (f.announcedAt || '').slice(0, 10) !== state.day) return false;
    if (state.mineOnly && !isMine(f)) return false;
    if (state.query) {
      const hay = [f.symbol, f.company, f.headline, f.category, f.reason, f.evidenceQuote].join(' ').toLowerCase();
      if (!hay.includes(state.query)) return false;
    }
    return true;
  }

  // ── Controls ──────────────────────────────────────────────────────────────

  function renderPromptSelect() {
    const select = $('promptSelect');
    select.replaceChildren();
    for (const p of state.data.prompts) {
      const label = `${p.version || p.hash.slice(0, 7)} · ${p.count} filings · ${fmtDay(p.firstDay)}–${fmtDay(p.lastDay)}`;
      select.append(el('option', { value: p.hash, text: label }));
    }
    if (state.data.prompt) select.value = state.data.prompt.hash;
    select.disabled = state.data.prompts.length < 2;
  }

  function renderDaySelect() {
    const days = [...new Set(state.data.filings.map((f) => (f.announcedAt || '').slice(0, 10)))].sort().reverse();
    const select = $('daySelect');
    select.replaceChildren(el('option', { value: 'all', text: 'All days' }));
    for (const d of days) select.append(el('option', { value: d, text: fmtDay(d) }));
    select.value = state.day;
  }

  function renderChips() {
    const pool = state.data.filings.filter((f) => matchesFilters(f, { ignoreRating: true }));
    const counts = { all: pool.length };
    for (const r of RATINGS) counts[r] = pool.filter((f) => f.materiality === r).length;
    const box = $('ratingChips');
    box.replaceChildren();
    for (const key of ['all', ...RATINGS]) {
      const name = key === 'all' ? 'All' : key.charAt(0).toUpperCase() + key.slice(1);
      box.append(
        el('button', {
          class: 'chip',
          type: 'button',
          'aria-pressed': String(state.rating === key),
          onclick: () => { state.rating = key; render(); },
        }, name, el('span', { class: 'n', text: counts[key] })),
      );
    }
  }

  // ── Table ─────────────────────────────────────────────────────────────────

  function row(f) {
    const tags = [];
    if (f.scope.includes('holding')) tags.push(el('span', { class: 'tag', text: 'holding' }));
    if (f.scope.includes('watchlist')) tags.push(el('span', { class: 'tag', text: 'watchlist' }));
    const due = state.resultsSoon.get(f.symbol);
    if (due) tags.push(el('span', { class: 'tag results', title: 'Results board meeting (NSE event calendar)', text: `results ${fmtDay(due)}` }));

    const rating = f.materiality || 'none';
    const dir = DIRECTION[f.direction] || { text: '—', cls: 'dir-unclear' };

    const title = shortHeadline(f.headline) || f.category || '(no headline)';
    const headline = f.link
      ? el('a', { href: f.link, target: '_blank', rel: 'noopener noreferrer', title: f.headline || '' }, title)
      : el('span', { title: f.headline || '' }, title);

    const flags = [];
    if (f.inputKind === 'headline') flags.push(el('span', { class: 'flag', text: 'Headline only — open the filing' }));
    for (const c of f.checks) {
      const text = FLAGS[c] || (/^(prompt blocked|empty answer)/.test(c) ? 'Model declined' : c);
      flags.push(el('span', { class: c === 'quote_edited' || c === 'reason_over_20_words' ? 'flag info' : 'flag', text }));
    }

    const day = (f.announcedAt || '').slice(0, 10);
    return el('tr', { class: isMine(f) ? 'mine' : null },
      el('td', { class: 'when' }, fmtDay(day), el('small', { text: (f.announcedAt || '').slice(11, 16) })),
      el('td', null, el('span', { class: 'sym', text: f.symbol }), tags, el('span', { class: 'company', text: f.company || '' })),
      el('td', null, el('span', { class: `pill pill-${rating}`, text: f.materiality || 'n/a' })),
      el('td', { class: `dir ${dir.cls}`, text: dir.text }),
      el('td', { class: 'what' }, headline,
        f.category && f.category.toLowerCase() !== title.toLowerCase().replace(/\.$/, '')
          ? el('span', { class: 'cat', text: f.category }) : null,
        f.reason ? el('span', { class: 'reason', text: f.reason }) : null),
      el('td', null, f.evidenceQuote ? el('div', { class: 'quote', title: f.evidenceQuote, text: `“${f.evidenceQuote}”` }) : ''),
      el('td', null, flags.length ? flags : el('span', { class: 'dir-unclear', text: '—' })),
    );
  }

  function render() {
    renderChips();
    const shown = state.data.filings.filter((f) => matchesFilters(f));
    if (state.sort === 'rating') {
      shown.sort((a, b) =>
        (RATING_RANK[a.materiality] ?? 3) - (RATING_RANK[b.materiality] ?? 3) ||
        String(b.announcedAt).localeCompare(String(a.announcedAt)));
    }
    $('rows').replaceChildren(...shown.map(row));
    $('kvShown').textContent = `${shown.length} of ${state.data.filings.length}`;

    const empty = $('emptyState');
    if (!shown.length) {
      empty.hidden = false;
      empty.textContent = state.data.filings.length ? 'No filings match these filters.' : 'No scored filings for this prompt yet.';
    } else {
      empty.hidden = true;
    }
  }

  function renderSummary() {
    const p = state.data.prompt;
    $('kvScored').textContent = p ? fmtScored(p.lastScored) : '—';
    $('kvCost').textContent = p ? `$${p.costUsd.toFixed(2)} at list price` : '—';
  }

  function showMessage(node) {
    $('rows').replaceChildren();
    const empty = $('emptyState');
    empty.hidden = false;
    empty.replaceChildren(node);
  }

  async function load(promptHash) {
    const url = '/api/move-signal/filings' + (promptHash ? `?prompt=${encodeURIComponent(promptHash)}` : '');
    let data;
    try {
      const res = await fetch(url);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      data = await res.json();
    } catch (err) {
      showMessage(el('span', { text: `Could not load the results (${err.message}). Is the app server running?` }));
      return;
    }
    state.data = data;
    state.day = 'all';
    if (!data.available || !data.prompts.length) {
      showMessage(el('span', null,
        'No scored filings yet. Score some with ',
        el('code', { text: 'python3 -m move_signal.materiality --live' }),
        ', then reload this page.'));
      return;
    }
    renderPromptSelect();
    renderDaySelect();
    renderSummary();
    render();
  }

  // ── Results soon (M2) ─────────────────────────────────────────────────────

  function soonChip(m) {
    const mine = isMine(m);
    const label = mine ? `${m.symbol} · ${m.scope.includes('holding') ? 'holding' : 'watchlist'}` : m.symbol;
    return el('span', { class: mine ? 'soon-sym mine' : 'soon-sym', title: [m.company, m.purpose].filter(Boolean).join(' — '), text: label });
  }

  function renderSoon(data) {
    $('soonDays').textContent = data.sessions.length ? data.sessions.map(fmtWeekday).join(' · ') : '';
    $('kvCalendar').textContent = data.lastFetch ? fmtScored(data.lastFetch) : 'never';
    const body = $('soonBody');
    if (!data.available) {
      body.replaceChildren(el('span', { class: 'soon-quiet' },
        'No results calendar yet. Fetch it with ', el('code', { text: 'python3 -m move_signal.results_calendar --live' }), '.'));
      return;
    }
    const notes = [];
    if (data.stale) {
      notes.push(el('div', { class: 'soon-warn', text: 'The calendar has not been fetched for two days, so meetings may have moved. Run the daily fetch.' }));
    }
    if (data.holidaysUnknownFor.length) {
      notes.push(el('div', { class: 'soon-quiet', text: `NSE has not published its ${data.holidaysUnknownFor.join(', ')} holidays yet, so trading days are counted as weekdays.` }));
    }
    const byDay = new Map();
    for (const m of data.meetings) {
      if (!byDay.has(m.eventDate)) byDay.set(m.eventDate, []);
      byDay.get(m.eventDate).push(m);
    }
    const days = [...byDay].map(([day, list]) => {
      const mine = list.filter(isMine);
      const rest = list.filter((m) => !isMine(m));
      const others = rest.length > SOON_FOLD
        ? el('details', null, el('summary', { text: `${rest.length} NIFTY 500 stocks` }), rest.map(soonChip))
        : rest.map(soonChip);
      return el('div', { class: 'soon-day' }, el('span', { class: 'd', text: `${fmtWeekday(day)} · ${list.length}` }), mine.map(soonChip), others);
    });
    if (!days.length && !data.stale) {
      days.push(el('span', { class: 'soon-quiet', text: 'No results meetings for your holdings, watchlist or the NIFTY 500 in these days.' }));
    }
    body.replaceChildren(...notes, ...days);
  }

  async function loadSoon() {
    let data;
    try {
      const res = await fetch('/api/move-signal/results-soon');
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      data = await res.json();
    } catch (err) {
      $('soonBody').replaceChildren(el('span', { class: 'soon-warn', text: `Could not load the results calendar (${err.message}).` }));
      return;
    }
    state.resultsSoon = new Map();
    for (const m of data.meetings) if (!state.resultsSoon.has(m.symbol)) state.resultsSoon.set(m.symbol, m.eventDate);
    renderSoon(data);
    if (state.data && state.data.filings.length) render();     // add the results tags to rows already shown
  }

  // ── Wiring ────────────────────────────────────────────────────────────────

  $('promptSelect').addEventListener('change', (e) => load(e.target.value));
  $('daySelect').addEventListener('change', (e) => { state.day = e.target.value; render(); });
  $('mineOnly').addEventListener('change', (e) => { state.mineOnly = e.target.checked; render(); });
  $('sortSelect').addEventListener('change', (e) => { state.sort = e.target.value; render(); });
  $('searchBox').addEventListener('input', (e) => { state.query = e.target.value.trim().toLowerCase(); render(); });

  load();
  loadSoon();
})();
