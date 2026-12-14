# Move signal — a personal "which stocks may move" attention list

Started 2026-12-14 on branch `move-signal`, from the plan in `data/claude_code_handoff.md` (untracked). It replaces the retired directional engine ([retired_engine_2026_12.md](retired_engine_2026_12.md)).

It is an **attention list**: each morning it lists the stocks most likely to make a larger-than-usual move, with plain reasons. It never says buy, sell or a price target, because nothing in this project has shown a directional edge after costs.

## Definitions

- **Big move:** the next session's absolute close-to-close return is at least 1.5 × the stock's standard deviation of daily returns over the previous 60 sessions.
- **Scope:** your holdings (`src/config/portfolio.js`), `move_signal/watchlist.json`, and the NIFTY 500. The NIFTY 500 list is CATALAN's frozen 2026-10-18 list.
  - The watchlist is the NIFTY 50 since 2026-12-15, at the owner's request, for now: NSE Indices' list dated 2026-12-14. With the holdings that makes 60 stocks, because 5 holdings are in the NIFTY 50.
  - TRENT is outside CATALAN's list, which excludes it, so it is in scope only through the watchlist. CATALAN fetches PDF text only for its own list, so TRENT's filings are scored on headlines until M4 fetches PDFs itself.

## Milestones

| | What | Status (2026-12-15) |
|---|---|---|
| M0 | Get CATALAN scoring running again | Cause found: the `GEMINI_API_KEY` repo secret was never added. The owner added it on 12-14, and the backlog of about 13,300 calls is draining on the free tier, newest first. **Off move_signal's path (owner, 12-15):** M1 has its own key, prompt and results. move_signal uses CATALAN's filing collection, never its scores. |
| M1 | Size score for each filing | v1 on 12-14 (200 filings, $0.13): procedural rows 89.5% low. Prompt v2 on 200 other filings, 12-14 and 12-15 ($0.14): 88.5% by my reading, events mostly high. Waiting for the owner's hand check of 50 rows. |
| M2 | Results calendar (`events_calendar`), "results in the next 3 sessions" | Built 12-14 (below). Pass test part 1 passed: the calendar listed 487 of last season's 488 NIFTY 500 results (99.8%). Part 2, the notice period, is measured live in the January–February 2027 season. The daily fetch runs as a GitHub Action from 12-15. |
| M3 | Market flags: relative volume by time of day, OI buildup, delivery spike, bulk/block deals, opening gap | Not started. Data is fetched when needed, not synced daily (owner, 12-15): Angel One for prices, volume and OI. Delivery % and bulk/block deals have no Angel One source (see Open). |
| M4 | Intraday collector on the Mac (08:30–15:40 IST, every 10–15 min) | Not started |
| M5 | Morning list (08:45 IST), alerts, `GET /api/move-signal/today`, dashboard card, email | Early slice built 12-14: a read-only page of scored filings (below). Not yet the morning list. |
| M6 | Scorecard: hit rate by reason against the base rate, judged on the forward 40 sessions | Not started. The thresholds go in this page **before** any results are looked at. Prices come from Angel One daily candles when needed; no NIFTY 500 backfill (owner, 12-15). |

## M1 — size score for each filing

**Code:** `move_signal/{config,prompt,transport,store,materiality}.py`. Tests are in `move_signal/tests/` (offline), with a `move_signal` job in `ci.yml`.

**Input**
- The company, category and headline.
- CATALAN's first-3-pages PDF text, capped at 15,000 characters. The 3-page rule is CATALAN's (`PDF_PAGE_WINDOW = 3`, frozen in its pre-registration; see `catalan/data/pdf_text.py`).
- When there's no clean text, the input is the headline alone. That covers scans and garbled PDFs, and companies outside the NIFTY 500, for which CATALAN extracts no text. Four holdings are affected: APLLTD, BAJAJHIND, REPCOHOME, TANLA.

**Selection**, in order:
1. Filings in the date window.
2. Scope.
3. CATALAN's own exclusions: trading window, newspaper copies, takeover disclosures, and its near-duplicate rule.
4. M1's procedural skip list: investor-meet notices, depository-participant certificates, the structural digital database. The first two are the largest categories in the corpus.

Filings are scored newest first.

**Output**, as JSON with a schema at temperature 0:
- `evidence_quote`, then `reason` (20 words at most), then `materiality` (high / medium / low), then `direction` (up / down / unclear).
- The quote comes first so the rating is conditioned on the evidence.

**Checks**, stored per row and never silently fixed:
- The quote must appear in the filing text. Only letters and digits are compared, so spacing, punctuation, curly quotes and PDF-extraction glitches (`from76.6`, `t:o`) are forgiven, and `...` may mark skipped words if the parts appear in order. A part that is mostly copied but altered (a dropped bracket, a reworded word) is flagged `quote_edited`; a part that can't be found is flagged `quote_not_in_text`.
- `--recheck` re-runs the quote check on stored results with the current checker. It makes no model calls and keeps the other checks.
- The reason must be 20 words or fewer.
- The values must be allowed ones.
- An unusable answer is stored with `materiality` NULL, so it isn't paid for again.

**Model:** `gemini-3.5-flash-lite`, the model CATALAN validated. It runs with its **own key**, `MOVE_SIGNAL_GEMINI_API_KEY`, and has no fallback to CATALAN's key. CATALAN uses its whole free quota, about 500 calls a day, while it catches up. The same safeguards as CATALAN apply:
- the served model must match;
- no thinking tokens;
- a per-day 429 stops the run.

**Cache key:** `(symbol, seq_id, prompt_hash, model_id)`. This is NSE's identity for the filing; CATALAN's local row id can change when its cache is rebuilt. A filing is never scored twice under the same prompt and model.

**Limits:**
- At most 300 calls per IST day.
- Every run prints its tokens and its cost at list price ($0.30 per million input tokens, $2.50 per million output), including cost per 100 filings.
- A dry run is the default.

**Run it**
```bash
python3 -m catalan.data.archive --rebuild          # bring CATALAN's local store up to date (adds rows only)
python3 -m move_signal.materiality                 # dry run: last 3 days, counts and estimated cost
python3 -m move_signal.materiality --since 2026-12-08 --limit 200 --live
python3 -m move_signal.materiality --report --since 2026-12-08
python3 -m move_signal.materiality --review 50 --since 2026-12-08   # CSV for the hand check
python3 -m move_signal.materiality --recheck                        # re-run quote checks, no model calls
```

**Acceptance (handoff)**
- On 200 recent filings, results, orders, M&A and senior management exits should mostly come out high.
- At least 90% of procedural rows should come out low.
- The owner hand-checks 50 rows (`--review 50`).
- The run prints its cost per 100 filings.

## M2 — results calendar (2026-12-14)

- **Why:** results days are the most dependable big-move days, so the list should know them in advance.
- **Source:** NSE's event calendar (`/api/event-calendar?index=equities`), which lists board meetings with a purpose and a description.
  - `move_signal/results_calendar.py` keeps the meetings whose purpose or description mentions financial results: one row per stock and day, in `move_signal_events_calendar`.
  - Each row carries its scope (holding, watchlist, nifty500; empty if outside), from `materiality.scope()`.
  - Each row also keeps when it was **first seen** (`fetched_at`, never updated) and **last seen** (`last_seen_at`). NSE's calendar has no announcement date, so the notice period can only be measured from our own daily snapshots.
- **"Soon"** is from today to the third trading day ahead.
  - Trading days skip weekends and NSE's equity holidays, kept in `move_signal/nse_holidays.json` (`sessions.py`).
  - On 2026-12-14 NSE had published only 2026, so 2027 counts weekdays only until its list is added. The page and `--soon` say so.
  - A weekend meeting inside the span counts: its results trade in the next session.
  - A meeting no fetch has listed for 48 hours is left out, since it has moved or been dropped.
  - "Last fetched" comes from the fetch log (`move_signal_fetches`), one row per live fetch, so it moves even when a fetch finds nothing new to save. A saved response loaded with `--from-file` doesn't count as a fetch.
- **Ground truth** is Turso's `earnings_events` (NSE results broadcasts).
  - It was six months behind (last broadcast 2026-06-07).
  - `--refresh-results` updates it with `quant_engine/data/backfill_earnings.py`'s fetchers: two requests a month, 3 seconds apart, starting a week before the latest broadcast.
  - The dry run saves what it fetched, and the live run adds those rows without asking NSE again (INSERT OR IGNORE on the table's own unique key).
- **Pass test**, agreed with the owner on 2026-12-14 to replace the plan's single test. That test needed the calendar as it stood before each meeting, which NSE doesn't keep.
  1. **Coverage, now:** for at least 90% of last season's NIFTY 500 results (a stock's first broadcast for a quarter end), the calendar lists a results meeting on the broadcast day or up to 2 days before. Two days allows for overnight broadcasts and two-day meetings.
     - **Result: Q2 FY27 (quarter end 2026-09-30, broadcast 1 Oct to 30 Nov): 487 of 488 = 99.8%, pass.**
     - The one miss, MMTC: the calendar has 10 Nov and the results came on the 13th, so the meeting most likely moved.
     - Without the quarter-end filter it is 487 of 489. The extra miss is Star Health's 20 Oct filing for the June quarter, a late refiling rather than a results day.
     - **Caveat:** this reads the calendar as it stands now, so a meeting that moved shows its final date. Part 2 measures what was known in advance.
  2. **Notice, live:** in the January–February 2027 season, at least 90% of NIFTY 500 results must have their meeting first seen at least 2 days before the broadcast. This needs the daily fetch running from now on. Check with `--check-lead --from 2027-01-01 --to 2027-02-28`.
- **Daily job:** `.github/workflows/move-signal-calendar.yml` runs `python -m move_signal.results_calendar --live` once a day. It is scheduled for 00:23 UTC (05:53 IST), weekends included.
  - It runs from `main` with the existing Turso repo secrets, so it doesn't depend on the Mac.
  - The time is off the hour because GitHub delays top-of-the-hour schedules most. Even so, GitHub has been starting this repo's scheduled jobs 11–15 hours late: CATALAN's 06:37 IST job started between 17:19 and 21:49 IST on 8–14 Dec. So expect this one in the evening. That is fine for meetings announced days ahead, but nothing time-critical should rely on a GitHub schedule.
  - It reads the holdings and the watchlist from `main`, so a watchlist change reaches the calendar's tags only once it is on `main`.
  - The repo is public, so the job's log is too. It prints counts only, never which stocks are holdings.
  - To run it by hand: GitHub → Actions → "Move signal results calendar" → Run workflow. A "dry run" box fetches and prints without writing.
  - A 403 or 429 from NSE fails the run, with no retry.
  - Added 2026-12-14 at the owner's request; first scheduled for 2026-12-15.
- **NSE politeness:**
  - one event-calendar request per run, through CATALAN's NSE session;
  - a 403 or 429 stops the run with no retry;
  - the holiday endpoint (`/api/holiday-master?type=trading`) was used once, on 2026-12-14, with the owner's approval. Add 2027 with `python3 -m move_signal.sessions --refresh --live` once NSE publishes it, asking the owner first.
- **Commands** (all dry runs unless `--live`):
  - `python3 -m move_signal.results_calendar [--live]`: today to 60 days ahead (the daily job);
  - `--soon`: results in the next 3 trading days;
  - `--refresh-results [--from-file F] [--live]`: update `earnings_events`;
  - `--check-coverage` / `--check-lead --from D --to D [--period-end D]`: the pass test;
  - `--from-file F`: load a saved event-calendar response instead of asking NSE.
- **Tests:** `move_signal/tests/test_results_calendar.py` (13, offline) covers:
  - parsing, dedupe and scope;
  - that a dry run writes nothing, and that the first sighting survives later fetches;
  - the fetch log: a fetch that saves nothing still counts, and a loaded file doesn't;
  - the soon window: weekend and holiday handling, stale and out-of-scope rows;
  - both checks;
  - the refresh dry run, and reuse of what the dry run saved.

## Page: scored filings (early M5 slice, 2026-12-14)

- **Where:** `http://localhost:3000/move-signal.html`, linked as "Move Signal" from the dashboard and fund navigation. Start the app with `npm run dev:all`.
- **What it shows:** one row per scored filing:
  - when it was filed (IST) and the stock, tagged if it's a holding or on the watchlist;
  - the rating, and whether the news reads as good, bad or unclear;
  - the headline, linked to NSE's PDF, with the model's reason;
  - the evidence quote and plain-word flags ("Headline only — open the filing", "Quote lightly edited", "Quote not found in filing").
- **Controls:** a prompt-version selector (defaults to the most recently used), rating chips with counts, day, "my holdings & watchlist", sort, and search.
- **Results strip (M2):** "Results in the next 3 trading days", above the filters, from `GET /api/move-signal/results-soon` (`getUpcomingResults`).
  - One line per day with its count. Holdings and watchlist come first, highlighted, and more than 12 NIFTY 500 names on one day fold into a list you open.
  - Filing rows for a stock with results due get a "results 15 Jan" tag.
  - It warns when the calendar hasn't been fetched for two days, and when a year's NSE holidays aren't loaded.
  - The Node side reads `move_signal/nse_holidays.json` for trading days and never reads CATALAN's files.
- **How it reads data:** `GET /api/move-signal/filings?prompt=<hash>` (`src/services/moveSignalService.js`) reads only the `move_signal_materiality` and `move_signal_prompts` tables, through the app's Turso client (`db` from `src/database/db.js`, loaded on first use so tests can pass a local client instead).
  - The scorer copies company, headline and `attachment_url` into its own rows, so the Node side never reads CATALAN's store, honouring the CATALAN boundary.
  - Links are shown only for https URLs on NSE hosts. NSE moved its archive from `nsearchives.nseindia.com` to `nsearchives.nseindia.in` in late 2026, and both are allowed.
  - All filing and model text is inserted as text, never as HTML.
- **Tests:** `tests/moveSignalService.test.mjs` covers missing tables, the version list and default, ordering and parsing, unsafe links, and a store without version labels.
  - For M2 it also covers trading days, the holiday file, a missing calendar, the fetch log, and the soon window: weekend meetings kept; stale, out-of-scope and past rows dropped; years with unknown holidays flagged.

## Storage: Turso since 2026-12-14

- **Where:** at the owner's request, results moved from the local file `move_signal/move_signal.db` to the app's Turso database, in tables prefixed `move_signal_` because that database is shared:
  - `move_signal_materiality`: the M1 results;
  - `move_signal_prompts`: the prompt version labels;
  - `move_signal_runs`: one row per run, which the daily call cap counts;
  - `move_signal_events_calendar`: M2's results meetings. Its `scope` column came after the table, so `ensure_schema` adds missing columns (`ADDED_COLUMNS`) on connect;
  - `move_signal_fetches`: one row per calendar fetch (M2), the source of "last fetched".
- **How it's built:** `store.py` takes any DB-API connection.
  - It uses quant_engine's Turso client when running, and `store.local()` (SQLite in memory) in tests, so the tests stay offline.
  - Rows come back as dicts from both.
  - A dry run never makes tables: `connect(create=False)` returns None when the store isn't there yet.
- **Writes:**
  - one row per filing as it's scored (each follows a model call, so a lost row would cost the call again);
  - `executemany` batches for `--recheck`;
  - batched multi-row inserts (`insert_many`) for bulk copies;
  - M2: one upsert per calendar fetch (`ON CONFLICT (symbol, event_date) DO UPDATE`, which keeps `fetched_at`). `--refresh-results` adds rows to the shared `earnings_events` table.
- **Copy:** `python3 -m move_signal.store --migrate-from move_signal/move_signal.db --live` (INSERT OR IGNORE; it checks every old key arrived).
  - On 2026-12-14 it copied 300 results, 2 prompt labels and 2 runs.
  - Every column matched, except `cost_usd` in 22 rows, which differs in the 16th significant digit because Turso's float encoding rounds the last digit differently.
  - The old file stays as a gitignored backup.
- **Shared code touched:** `quant_engine/data/turso_client.py` `execute()` now raises `RuntimeError` with Turso's message on a failed statement (it raised `KeyError: 'response'`). `src/database/db.js` now exports `db`.

## M6 thresholds

*Write these before looking at any M1–M5 results.* Not written yet.

## Project Usage

- **2026-12-14:** M1 built offline: the module, the prompt (hash `47d16bc152087cd5`), the store, the transport and 21 tests. It has not run live yet.
  - A run that crashes or is interrupted is still recorded, so it counts toward the daily cap.
  - An answer cut off at the token limit is flagged `cut_off_at_token_limit`.
- **First real dry run, 2026-12-14**, after rebuilding CATALAN's local store (96 MB, filings through 12-11):

  | Step | Filings |
  |---|---|
  | In the window 12-08 to 12-11 | 1,657 |
  | In scope | 560 |
  | Removed by CATALAN's category exclusions | 53 |
  | Removed as near-duplicates | 7 |
  | Removed by M1's procedural skip list | 99 |
  | Left to score | 401 |

  - That is about 100 filings a day.
  - Of the newest 200, 192 have PDF text and 8 are headline only.
  - Estimated input is about 264k tokens, or about $0.12 at list price. That is about $0.06 per 100 filings, so about $1–2 a month at the usual volume, and under $6 even if the 300-a-day cap is hit every day.
- **Key, 2026-12-14:** the owner added `MOVE_SIGNAL_GEMINI_API_KEY` to the repo `.env`, which git ignores. It runs on its own quota: all 200 calls went through right after CATALAN had spent its free quota.
- **First live run, 2026-12-14 (prompt v1 `47d16bc152087cd5`, filings 12-08 to 12-11):**
  - 200 of 200 scored, 0 failed, in 25 minutes.
  - Tokens: 318,755 in and 15,271 out, so **$0.134 at list price, or $0.067 per 100 filings** (about $2 a month at around 100 filings a day). The dry-run estimate was 17% low, so it now assumes 3.3 characters per token.
  - Ratings: high 52, medium 45, low 103. Direction: up 88, down 13, unclear 99.
  - Evidence check: none of the quotes were invented. The first checker flagged 30 of them, all copies with small differences: `...` skips, curly quotes, dropped DIN brackets, PDF spacing glitches. After the fix (`--recheck`), 186 are clean, 12 are `quote_edited`, and 2 are `quote_not_in_text` (a reformatted rupee amount and an altered agency name). 3 reasons ran over 20 words.
  - **Acceptance, my reading before the owner's hand check:**
    - Orders, M&A and senior exits mostly came out high. Orders were 9 of 13 high, and the 4 mediums were small for the company.
    - The big M&A items were all high: Sun Pharma–Organon, Motherson–Autocruis, the Vedanta scheme, CUMI–Infineon, the SAIL OFS.
    - Exits: NTPC Green MD/CFO were high; Ola Electric's COO was medium, which is below CEO/CFO per the rubric.
    - **Results were barely tested:** there was only one results filing that week (Star Health, high). Re-check in mid-January, when Q3 results arrive.
    - **Procedural rows: 77 of 86 low (89.5%), just under the 90% bar.** All 9 misses are procedural steps of a larger event, rated by the event's size:
      - UPL's EGM notice for a share swap, Chola Finance's postal-ballot result on a QIP, Ramco Cements' merger effective date and its AOA amendment, and PRIVISCL's court-ordered meeting notice were rated high.
      - UCO Bank's schedule of investor meetings about a fund raise was also high.
      - NBCC's merger hearing date, GE Shipping's buyback closure and Signature Global's rating reaffirmation were medium.
    - Other over-ratings:
      - Routine debt was rated high: Titan's NCDs, Bank of India's bonds, the early close of Adani Enterprises' NCD issue.
      - PSU appointments were rated high: BEML Director (Finance), a SAIL Executive Director.
    - Headline-only filings, 8 of 200: six PDFs were unreadable (scans or protected) and two attachments were empty. Bandhan Bank's two unreadable filings, which the owner holds, got opposite guesses, high/down and low.
  - **Proposed prompt v2**, awaiting the owner's approval:
    1. A step in an already-announced event is low: meeting notices, voting results, record, effective and hearing dates, buyback closure, rating reaffirmation, investor-meeting schedules.
    2. Debt raising or repayment (NCDs, bonds, commercial paper) is low unless it signals stress. Equity raising (QIP, preferential, rights, OFS) stays high.
    3. Appointments are medium at most. CEO, MD or CFO exits stay high.
    4. With no readable text and an uninformative headline, the rating is medium and the direction unclear.
    - Validate v2 on 200 **different** filings (12-04 to 12-07), so it isn't graded on the rows it was tuned on. Then the owner hand-checks 50 of those.
- **2026-12-14, later:** the owner approved prompt v2 and the page.
  - Prompt v2 (hash `ec607dbaa35534b9`) is `VERSION = "v2"` in `prompt.py`, with `HISTORY` keeping v1's label.
  - Its validation runs on 200 filings from 12-04 to 12-07, newest first: 100 on 12-14 within the daily cap, and 100 after midnight IST.
  - `store.py` gained the `company`, `headline` and `attachment_url` columns, added to older files on connect, and a `prompts` table of version labels.
  - `--recheck` filled in those details for the 200 v1 rows.
- **2026-12-14, M2 built.** The owner approved four things: building M2, one fetch of NSE's holiday list, the two-part pass test, and moving the store to Turso.
  - Built: `results_calendar.py`; `sessions.py` with `nse_holidays.json`; the `scope` column and the fetch log; `GET /api/move-signal/results-soon`; and the page strip. Tests: 13 Python and 5 Node.
  - NSE requests that day (IST):
    - the event-calendar probe at 10:21;
    - the holiday list at 11:01;
    - event-calendar fetches at 11:10 and 11:19;
    - 16 results requests around 11:12, 3 seconds apart, as `backfill_earnings.py` paces them.
    - From 11:01 on they came closer together than the plan's 10 minutes between polls. NSE answered every one normally. The daily job makes one request a day.
  - Loaded the October–December 2026 calendar from the response saved that morning, with no second request. It had 2,750 board meetings, 2,486 of them for results, and 498 of those in scope.
  - The first daily fetch (12-14 to 2027-02-12) found 17 board meetings. 3 are for results, all NIFTY 500: INDIACEM on 16 Jan, ULTRACEMCO on 18 Jan, COFORGE on 22 Jan.
  - `--refresh-results` fetched 8,587 broadcasts (31 May to 14 Dec, 16 requests) and added 8,517 rows to `earnings_events` (106,982 → 115,499).
  - Pass test part 1: 487 of 488 = 99.8%, pass (details in the M2 section).
- **2026-12-14, later:** at the owner's request, added the daily GitHub Action (`move-signal-calendar.yml`) and pushed `move-signal` to `main`.
  - It was checked on a clean copy of the commit, with no `.env` and Turso settings from the environment only: the move_signal tests pass, and the daily command reads holdings, watchlist, the NIFTY 500 list and Turso.
- **2026-12-15, prompt v2 validated.** The second 100 filings ran at 00:05 IST: 100 of 100, 0 failed, $0.071.
  - All 200 (12-04 to 12-07): high 37, medium 53, low 110. $0.140, or $0.070 per 100 filings. Checks: 12 `quote_edited`, 3 `reason_over_20_words`, 1 `quote_not_in_text`.
  - **My reading, before the owner's hand check:**
    - Procedural rows: 85 of 96 low (88.5%), just under the 90% bar again (v1: 89.5%, on other filings). Counted as procedural: ESOP items, exchange queries, rating affirmations and ESG ratings, routine debt, investor meetings and presentations, admin notices, meeting notices and voting results, and steps of earlier events.
    - v2 fixed most of v1's misses: ESOP items, voting results, investor meetings, commercial paper and NCDs, and rating affirmations now come out low.
    - The 11 misses: steps of big capital raises (IDFC First Bank's EGM notice, Fortis's postal-ballot notice, Poonawalla's QIP closing and allotment, Choice International's bonus AOA change and EGM proceedings); debt (Union Bank's USD 2 billion note programme and its rating); ratings (New India Assurance's affirmation, JSW Infrastructure's ESG rating); and one headline-only investor presentation (Aditya Birla Capital).
    - Events: equity raises (the IREDA and AU Bank QIPs), Fortis's acquisition and Jubilant FoodWorks' CFO exit came out high. United Spirits' CFO change came out high once and medium twice. Results are still untested: the window had none.
    - Over-ratings for large companies: IOC's ₹16,649 crore project approvals, NBCC's MoU, Coal India's sponsor support, JK Cement's site accident, Emcure's one-notch rating upgrade (two filings), and ONGC's chairman appointment, which the rubric caps at medium. The prompt doesn't tell the model how big the company is.
  - Hand-check file: `move_signal/review/review_2026-12-04_2026-12-07_n50.csv` (gitignored).
- **2026-12-15, the owner's decisions:**
  - M0 is off move_signal's path (see Milestones).
  - No NIFTY 500 price backfill and no daily market-data sync. move_signal fetches what it needs when it needs it: Angel One daily and 15-minute candles, quotes and OI buildup. It stores only its own flags and their outcomes. The failed 12 Dec EOD sync is not being looked into.
  - The watchlist is the NIFTY 50 for now (see Definitions).
- **Open:**
  1. The owner hand-checks 50 v2 rows: `move_signal/review/review_2026-12-04_2026-12-07_n50.csv` (gitignored).
  2. PDF text for the four holdings outside the NIFTY 500. CATALAN's `pdf_text.fetch`/`extract` can be reused in M4.
  3. M2:
     - check the first scheduled runs of the daily fetch (from 2026-12-15);
     - add NSE's 2027 holidays when they're published;
     - before part 2's check, update `earnings_events` with `--refresh-results`. That writes to a shared table, so ask the owner first;
     - run pass test part 2 after the January–February season;
     - check M1 on results filings then.
  4. M3–M6. Before M3: delivery % and bulk/block deals come only from NSE's daily files, and the plan allows only NSE's announcements and calendar endpoints. Ask the owner whether to fetch those files (one or two a day) or drop the two flags.
  5. Put the watchlist on `main`, asking the owner first, so the daily calendar job tags with it.
