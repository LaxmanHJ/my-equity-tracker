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
| M3 | Market flags: relative volume by time of day, OI buildup, delivery spike, bulk/block deals, opening gap | Started 12-15. Delivery % and bulk/block deals come from NSE's daily files, fetched each evening into Turso (`nse_daily.py`, section below; owner, 12-15). Its schedule is not set yet. The Angel One flags (relative volume, OI buildup, opening gap) are not started; that data is fetched when needed, not synced daily (owner, 12-15). |
| M4 | Intraday collector on the Mac (08:30–15:40 IST, every 10–15 min) | Not started |
| M5 | Morning list (08:45 IST), alerts, `GET /api/move-signal/today`, dashboard card, email | Early slice built 12-14: a read-only page of scored filings (below). Not yet the morning list. Design notes agreed 12-15 (below): a 09:12 opening-gap update and "already moved" context. |
| M6 | Scorecard: hit rate by reason against the base rate, judged on the forward 40 sessions | Thresholds approved 12-15, written before any results were looked at (section below). The practice run's filings are being scored 12-15 to 12-17; its scorecard runs once M3, M5 and M6 are built. Prices come from Angel One daily candles when needed; no NIFTY 500 backfill (owner, 12-15). |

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
- **Tests:** `tests/moveSignalService.test.mjs` covers missing tables, the version list and default, ordering and parsing, unsafe links, and a store without version labels. `.claude/skills/verify/scripts/move_signal_page.py` (since 2026-12-25) loads the page itself in headless Chrome, against a throwaway database.
  - For M2 it also covers trading days, the holiday file, a missing calendar, the fetch log, and the soon window: weekend meetings kept; stale, out-of-scope and past rows dropped; years with unknown holidays flagged.

## Storage: Turso since 2026-12-14

- **Where:** at the owner's request, results moved from the local file `move_signal/move_signal.db` to the app's Turso database, in tables prefixed `move_signal_` because that database is shared:
  - `move_signal_materiality`: the M1 results;
  - `move_signal_prompts`: the prompt version labels;
  - `move_signal_runs`: one row per run, which the daily call cap counts;
  - `move_signal_events_calendar`: M2's results meetings. Its `scope` column came after the table, so `ensure_schema` adds missing columns (`ADDED_COLUMNS`) on connect;
  - `move_signal_fetches`: one row per calendar fetch (M2), the source of "last fetched";
  - `move_signal_delivery`, `move_signal_deals` and `move_signal_nse_files`: M3's NSE daily files (section below).
- **How it's built:** `store.py` takes any DB-API connection.
  - It uses quant_engine's Turso client when running, and `store.local()` (SQLite in memory) in tests, so the tests stay offline.
  - Rows come back as dicts from both.
  - A dry run never makes tables: `connect(create=False)` returns None when the store isn't there yet.
- **Writes:**
  - one row per filing as it's scored (each follows a model call, so a lost row would cost the call again);
  - `executemany` batches for `--recheck`;
  - batched multi-row inserts (`insert_many`) for bulk copies;
  - M2: one upsert per calendar fetch (`ON CONFLICT (symbol, event_date) DO UPDATE`, which keeps `fetched_at`). `--refresh-results` adds rows to the shared `earnings_events` table;
  - M3: one batched insert per table per evening run, about 65 rows.
- **Retries (2026-12-15):** every write goes through `store.write()`, which retries a dropped or timed-out connection up to 3 times, 2 s and then 4 s apart.
  - Why: a practice scoring batch crashed when Turso closed the connection while a result was being saved.
  - Every write is an INSERT OR IGNORE, an upsert, or a REPLACE of a run's own row, so a repeat can't duplicate anything. SQL errors aren't retried.
- **Copy:** `python3 -m move_signal.store --migrate-from move_signal/move_signal.db --live` (INSERT OR IGNORE; it checks every old key arrived).
  - On 2026-12-14 it copied 300 results, 2 prompt labels and 2 runs.
  - Every column matched, except `cost_usd` in 22 rows, which differs in the 16th significant digit because Turso's float encoding rounds the last digit differently.
  - The old file stays as a gitignored backup.
- **Shared code touched:** `quant_engine/data/turso_client.py` `execute()` now raises `RuntimeError` with Turso's message on a failed statement (it raised `KeyError: 'response'`). `src/database/db.js` now exports `db`.

## M3: NSE's daily files (2026-12-15)

`move_signal/nse_daily.py`. Angel One has no delivery % and no bulk or block deals. On 12-15 the owner approved fetching NSE's daily files each evening, and asked for them in the database rather than a file on the Mac.

- **Files:** three plain files from NSE's archive site, `nsearchives.nseindia.com` (no API and no warm-up page):
  - `MTO_DDMMYYYY.DAT`, the delivery position, one file per session, kept by NSE;
  - `bulk.csv` and `block.csv`, the latest session's deals. NSE replaces them each session and keeps no archive.
- **Timing:** on 14 Dec NSE posted the delivery file at 16:46 IST and the deal files at 18:07 IST (their Last-Modified headers).
  - The job is meant to run at about 20:00 IST; from 19:30 IST it expects that day's files.
  - A file without deals has no date in it, so its session comes from its Last-Modified time.
- **Kept:** the holdings and the watchlist, 60 stocks, EQ series only (as `delivery_data` was), in Turso:
  - `move_signal_delivery`: the session's delivery %;
  - `move_signal_deals`: deals in those stocks;
  - `move_signal_nse_files`: one row per file and session, so a session without deals can be told apart from one never fetched.
  - That is about 65 rows a session. Nothing is deleted: the owner had suggested keeping 20 days, but in Turso the rows are tiny, about 16,000 a year, and deleting would only cost extra writes.
- **Politeness:** 3 requests an evening, 3 s apart, with the browser user agent of quant_engine's backfills. A 403 or 429 stops the run, and what was already fetched is kept.
- **Gaps:**
  - The next run fetches delivery files missed on earlier evenings, up to 5 sessions back.
  - Deal files can't be fetched later. A missed evening leaves that session's deals unknown, and `--flags` shows the file as not fetched.
- **History:** `--seed` copied the 20 sessions from 13 Nov to 11 Dec (1,200 rows, no gaps) from `delivery_data`, read only.
- **Flags:** they say how much, never which way.
  - Delivery spike: the session's delivery % is at least 1.3 times its median over the 20 earlier sessions. A stock with fewer than 20 earlier sessions gets no spike flag.
  - Deal: any bulk or block deal in the session.
- **Why 1.3:** a read-only count over `delivery_data` for the 60 stocks, 2025-01-01 to 2026-12-11 (23,089 stock-days). It counted flags only, and looked at no price moves.

  | Ratio | Stock-days | Flags a session (median, 90th percentile, most) |
  |---|---|---|
  | 1.3 | 4.1% | 2, 5, 28 |
  | 1.5 | 0.7% | 0, 1, 8 |
  | 2.0 | 0.1% | 0, 0, 1 |

  - 1.5 would give about 17 flags in 40 sessions, under the scorecard's 30, so 1.3.
  - The setting may change until the scorecard window starts (M6 rules); a change is logged here.
  - The earlier study's spike (a z-score above 2 over 60 sessions, [delivery_spike.md](delivery_spike.md)) was a different test, of direction.
- **First live run:** 2026-12-15 at about 01:35 IST, for 14 Dec. It kept 60 delivery rows; none of our stocks had a deal (the files held 187 bulk and 5 block deals). Flags: ADANIPORTS 1.41 times its median, TCS 1.30 times.
- **Pilot:** unchanged. Delivery is still left out there, because `delivery_data` has nothing from 5 Aug to 11 Nov. Deals in the pilot come from `bulk_block_deals` (to 11 Dec).
- **Commands:**

  ```bash
  python3 -m move_signal.nse_daily                    # dry run of the evening job
  python3 -m move_signal.nse_daily --live             # the evening job
  python3 -m move_signal.nse_daily --seed [--live]    # copy 20 sessions of history from delivery_data
  python3 -m move_signal.nse_daily --flags [--day 2026-12-14]
  ```

- **Schedule (owner, 12-15): GitHub, every 2 hours.** `.github/workflows/move-signal-nse.yml` runs at :17 UTC (:47 IST) every 2 hours with `--live --counts-only`.
  - The log is public, so it prints counts and never a stock: our stocks include the holdings.
  - Most runs find nothing missing and ask NSE for nothing, so NSE sees about 3 requests a day.
  - A 403 or 429 fails the run, and nothing is retried before the next one.
  - Pushing a change to the workflow file starts one run. That run also checks, with one small request, that NSE's archive answers GitHub's machines.
- **Why every 2 hours, not one daily time:** editing the time doesn't help, because the delay changes. From GitHub's public run history, CATALAN's job set for 06:37 IST started late by these medians: Aug 0.7 h, Sep 4.8, Oct 7.8, Nov 7.0, Dec 13.3.
  - In the two weeks to 14 Dec it ranged from 0.8 to 21.6 h late, and 3 Dec had no run.
  - Moving that job earlier and off the hour on 29 Sep didn't help.
  - A session's deal files can be fetched for about 22 hours, so several 2-hourly runs land in each window even when GitHub is hours late.
- **The Mac, tried first:** a launchd agent, set up by `move_signal/scheduled/install_mac.sh`.
  - It ran at 20:00 every day and at login; `nse_daily.sh` retried twice and logged to `~/Library/Logs/move_signal/`.
  - macOS's privacy protection stops background jobs from reading the Desktop folder, where the project lives. The first run failed before anything ran ("Operation not permitted", exit 126).
  - The owner chose GitHub instead, so the agent was removed.
  - The scripts stay for M4 and M5, which run in the background on the Mac and will hit the same block. Those need the project moved out of Desktop, or Full Disk Access for `/bin/bash`.
- **Not yet:** the Angel One flags; the one call that returns every flag for every stock in under 60 seconds (M3's acceptance test).

## M5 design notes (2026-12-15)

Not built yet. Agreed with the owner on 2026-12-15, after they asked how the list deals with news that is already priced in before they can trade. These notes refine the plan's M5.

- **Opening-gap update, about 09:12 IST.** NSE's pre-open auction takes orders from 09:00 to 09:08 and sets the opening price by about 09:12; normal trading starts at 09:15.
  - Once the opening price is set, send a short follow-up for each stock on that morning's list: the gap in %, and as a multiple of the stock's usual daily move (σ60). For example: "opens +3.1%, 2.4× its usual day".
  - The owner sees how much is already priced in before they can trade.
  - It takes one or two quote calls through Angel One's `fetchQuotes` (50 stocks a call). When building it, check that the quote shows the auction's opening price by then.
  - Context only: it adds no flag and changes no points, so the scorecard doesn't judge it.
- **"Already moved" context.**
  - Next to each flag on the list, show the previous session's move, in % and as a multiple of the usual daily move. On an alert, show the move so far that day.
  - This catches news that leaked, or was expected, before the filing.
  - Context only, like the gap update.
- **Results soon stays on through the session after the results meeting.** Results often come out after the close, so the big move comes in the next session. A reason that stopped at the meeting day would fail the scorecard for the wrong reason. Settle this before the window starts.
- **No direction.** Whether a move carries on or reverses after the open is a question about direction, and neither the list nor the scorecard answers it.
  - The project's own tests found that NSE's largest one-day moves tend to carry on rather than reverse ([short_horizon_reversal.md](short_horizon_reversal.md)). Drift after results had the expected shape but missed its pre-set bar, and more data weakened it ([pead.md](pead.md)).
  - No trading rule in either direction has passed its tests: costs or the pass mark stopped each one.
  - Each flagged stock's open and close are stored, so the data exists if the owner ever reopens that question.

## M6 thresholds

**Approved by the owner on 2026-12-15.** Drafted the same day, with the after-the-open score added at the owner's request. Written before any flag had been compared with a price move. The base rate and the power figures below come from NIFTY 50 prices up to 22 Oct 2026, with no flags involved. Nothing here changes except by a dated amendment at the end of this section.

**What is judged**
- Every flag the list sends: one reason for one stock, on the morning list or in an alert. A stock with two reasons on one day counts once for each reason, and once in the "any reason" row.
- Holdings and watchlist stocks only (60 today). Each day is judged against that day's holdings and watchlist, so the watchlist can change.
  - NIFTY 500 stocks outside the watchlist aren't judged, and the list leaves them out during the window (owner, 2026-12-15).
- Size only. Direction is never judged, and the list never says up or down.

**Big move**, the plan's definition made exact
- Session D's return is r = close(D) ÷ close(D−1) − 1, from Angel One's daily candles, fetched after the close. The closes used are stored with the outcome, so later data revisions don't change it.
- σ60 is the sample standard deviation of the stock's 60 daily returns before D, not including D. A stock with fewer than 61 earlier closes isn't judged.
- A big move is |r| ≥ 1.5 × σ60.
- Left out: any stock-day that is a record date for a dividend, bonus, split, rights issue or demerger. Under T+1 settlement the record date is the ex-date. The dates come from the stock's "Record Date" filings in CATALAN's store.
  - After a bonus, split, rights issue or demerger, the next 60 sessions are left out too, if the fetched prices show the jump.
- Any |r| of 20% or more is held for a hand check before it counts. In today's NIFTY 50 there was one such day from September 2024 to October 2026, a real move: Adani Enterprises, −22.6% on 21 Nov 2024.

**Which session a flag is judged on**
- **Morning list for session D:** judged on D's move. It counts only if it was sent by 09:00 IST, before the pre-open. A later list is kept but not judged.
- **Alert during session D:** judged on the rest of D, from the end of the 15-minute candle in which it was sent to the close. That stretch is a big move if it is at least 1.5 × σ60 × √(minutes left ÷ 375). Alerts sent after 15:00 aren't judged.
- **After the open (morning list only):** each flag is also scored on D's open-to-close move, oc = close(D) ÷ open(D) − 1.
  - The open is the price set by NSE's pre-open auction, so it already includes overnight news. This score shows whether anything was left to see after 09:15.
  - The move is big if |oc| ≥ 1.5 × the sample standard deviation of the stock's 60 open-to-close returns before D. It is compared with the stocks without the reason, as the main score is.
  - Alerts don't need it: they are already scored only from after the alert.

**Base rate: the same day, not an average**
- From January 2025 to October 2026, 12.9% of stock-days in today's NIFTY 50 were big moves (2,875 of 22,289).
- The share swings from day to day: 10% on the median day, 2% at the 10th percentile, 28% at the 90th, and 84% at the most.
- So each flag is compared with the watchlist stocks that didn't have that reason that same day: the share of them that made a big move. For an alert, that share covers the same stretch of the day.
- A reason's expected hits are the sum of those shares over its flags. This stops a reason looking good only because its flags fall on busy days. Using only the stocks without the reason stops a reason that flags many stocks at once, as results-soon will in season, from being compared with itself.
- A day with outcomes for fewer than 40 watchlist stocks isn't judged, and neither are a reason's flags on a day when fewer than 20 watchlist stocks lack that reason.

**The rule: keep a reason only if it is clearly above the base rate.** After 40 judged sessions, a reason stays on the list only if all three hold:
1. it has at least 30 judged flags;
2. its hits are at least 1.5 × its expected hits;
3. a one-sided exact test, with each flag at its own day's rate, puts the chance of that many hits from a useless reason under 5%.

What this means in practice, at a 12.9% base rate:
- **Hits needed:** 8 of 30 flags (27%), or 20 of 100 (20%).
- **A real effect passes:** a true 2× lift passes about half the time with 30 flags and 93% of the time with 100. A true 1.5× lift passes about half the time with 100 flags or more.
- **A useless reason passes** about 3% of the time. With 6–8 reasons, that's about a 1-in-5 chance that one passes by luck. So the same rule runs again after every further 40 sessions, and a reason that fails then is dropped.
- **Too few flags:** a reason with fewer than 30 flags at session 40 is judged once more at session 80. If it is still under 30, it is dropped as too rare to matter.
- **The whole list:** the "any reason" row says, by the same rule, whether the list as a whole beats the base rate.
- **After the open:** the same three-part rule is applied to the after-the-open score, but it doesn't decide keep or drop.
  - A kept reason that passes it is labelled "still moves after the open".
  - One that fails is labelled "priced in at the open": its move is usually done by 09:15.
- **Points:** hit rates for 1, 2, and 3 or more points are reported, but they decide nothing.

**The window**
- **Start:** the first session whose list is sent by 09:00 IST from the Mac job, after the pilot has run. The aim is early January 2027, so the 40 sessions cover the January–February results season.
- **Missed sessions:** a session without a list sent by 09:00 doesn't count, and its alerts aren't judged. The window runs until 40 sessions count.
- **Frozen during the window:** the reasons and their settings, the points, M1's prompt and model, both big-move definitions and this rule.
  - A bug fix is allowed. It is logged below with its date, and the affected reason's count starts again from the fix.
  - Flags are judged as they were sent and never recomputed.
- **Reports:** the nightly report shows the running numbers, but nothing is kept or dropped before session 40.

**Logging**, in Turso:
- `move_signal_flags`: each flag as sent, with the session, the time sent, the stock, the reasons and the points. Alerts also record the 15-minute candle used.
- `move_signal_outcomes`: one row per watchlist stock per session. It holds the open and the two closes, both standard deviations and both returns, and whether each was a big move or why the day was left out.

**Pilot (exploratory; it decides nothing)**
- Before the window, the same scoring runs on late October to mid-December. It covers only the reasons that can be rebuilt as they would have looked at the time:
  - relative volume, from Angel One daily volume;
  - bulk and block deals, from `bulk_block_deals` (to 11 Dec);
  - high-size filings. A dry run found 702 filings for the 60 stocks from 23 Oct to 11 Dec, 33 already scored. The owner approved scoring the other 669 (about $0.47, three days of the daily cap) on 2026-12-15.
- Results-soon in the pilot uses the calendar fetched on 14 Dec, which knows the final dates, so its number is optimistic.
- OI and delivery are left out, because their history has gaps.
- Reasons and points may still change after the pilot, until the window starts. Changes are logged.

**Amendments:** none yet.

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
- **2026-12-15, later:** at the owner's request, pushed the watchlist commit to `main` (b3c1dfa; CI green), and drafted the M6 thresholds.
  - Two read-only checks set the numbers: today's NIFTY 50 big-move rate from `price_history`, and a dry-run count of the pilot's filings. No flag has been joined to a return.
  - Stored prices look adjusted for past corporate actions: no jump at HDFC Bank's 2025 bonus or Bajaj Finance's 2025 split. CATALAN's store has every company's "Record Date" filings (384 since September), which the draft uses to leave out ex-dates.
- **2026-12-15, after that:** the owner asked how the list deals with news that is already priced in before they can trade, with mean reversion in mind. Agreed and written up:
  - an after-the-open score in the M6 draft, which labels reasons but doesn't decide keep or drop;
  - for M5, a 09:12 opening-gap update and "already moved" context (M5 design notes).
- **2026-12-15, approval:** the owner approved the M6 thresholds as a whole, including leaving NIFTY 500 names off the list during the window, and the practice run's filing scoring.
  - The thresholds are frozen from here; changes only by dated amendment.
  - Scoring started at 00:58 IST: 200 filings that day within the cap, then 300 and 169 at 00:05 IST on 12-16 and 12-17.
- **2026-12-15, practice scoring stopped:** the first batch stopped after 37 calls: Turso closed the connection while a result was being saved.
  - 36 results were saved ($0.025); one call's result was lost, and that filing will be scored again.
  - Fixed with retries on dropped connections (`store.write`, 5ccc783, 2 tests).
  - The day's other 163 calls ran from 01:06 IST: 163 saved, 0 failed, $0.111 at list price. Seven failed checks: 5 edited quotes, 2 reasons over 20 words.
  - That made 232 of the 702 scored and filled the day's cap of 300 calls. The other 470 follow at 00:05 IST: 300 on 12-16, then 170 on 12-17.
- **2026-12-15, M3 started:** the owner approved fetching NSE's daily files each evening, and asked for them in the database.
  - Built `nse_daily.py`, three `move_signal_*` tables, `sessions.last_sessions` and 11 offline tests (section above).
  - First live run: 1,200 history rows copied from `delivery_data`, then 14 Dec's files.
- **2026-12-15, schedule:** the owner asked why GitHub's times can't simply be edited (the delay changes; numbers in the M3 section), then for options other than GitHub. They chose the Mac and asked to push.
  - Installed the launchd agent with `move_signal/scheduled/`.
  - Its first run was blocked by macOS's Desktop protection, before anything ran (M3 section).
- **2026-12-15, GitHub instead:** the owner chose GitHub every 2 hours over moving the project or Full Disk Access for bash.
  - Added `move-signal-nse.yml`, and `--counts-only` with 1 test.
  - Removed the Mac agent; its scripts stay.
- **Open:**
  1. The owner hand-checks 50 v2 rows: `move_signal/review/review_2026-12-04_2026-12-07_n50.csv` (gitignored).
  2. PDF text for the four holdings outside the NIFTY 500. CATALAN's `pdf_text.fetch`/`extract` can be reused in M4.
  3. M2:
     - check the first scheduled runs of the daily fetch (from 2026-12-15);
     - add NSE's 2027 holidays when they're published;
     - before part 2's check, update `earnings_events` with `--refresh-results`. That writes to a shared table, so ask the owner first;
     - run pass test part 2 after the January–February season;
     - check M1 on results filings then.
  4. M3–M6.
     - M3's NSE files: check the first GitHub runs. Does NSE answer GitHub's machines? After a week, does `move_signal_nse_files` hold all three files for every session?
     - Then the Angel One flags (relative volume by time of day, OI buildup, opening gap), and the one call that returns every flag.
  5. Finish scoring the practice run's filings: batches at 00:05 IST on 12-16 and 12-17 (300, then 170), or by hand with `python3 -m move_signal.materiality --since 2026-10-23 --until 2026-12-11 --no-universe --live`. The daily cap and the cache stop anything being scored twice.
