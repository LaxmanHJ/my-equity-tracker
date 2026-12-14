# Move signal — a personal "which stocks may move" attention list

Started 2026-12-14 on branch `move-signal`, from the plan in `data/claude_code_handoff.md` (untracked). It replaces the retired directional engine ([retired_engine_2026_12.md](retired_engine_2026_12.md)).

It is an **attention list**: each morning it lists the stocks most likely to make a larger-than-usual move, with plain reasons. It never says buy, sell or a price target, because nothing in this project has shown a directional edge after costs.

## Definitions

- **Big move:** the next session's absolute close-to-close return is at least 1.5 × the stock's standard deviation of daily returns over the previous 60 sessions.
- **Scope:** your holdings (`src/config/portfolio.js`), `move_signal/watchlist.json`, and the NIFTY 500. The NIFTY 500 list is CATALAN's frozen 2026-10-18 list.

## Milestones

| | What | Status (2026-12-14) |
|---|---|---|
| M0 | Get CATALAN scoring running again | Cause found: the `GEMINI_API_KEY` repo secret was never added. The owner added it on 12-14 and the first run is scoring. The backlog of about 13,300 calls is draining on the free tier, newest first. |
| M1 | Size score for each filing | First live run done 12-14 (200 filings, $0.13). Orders, M&A and exits mostly high; procedural rows 90% low, right at the bar. Prompt v2 proposed (below), then the owner's hand check. |
| M2 | Results calendar (`events_calendar`), "results in the next 3 sessions" | Not started |
| M3 | Market flags: relative volume by time of day, OI buildup, delivery spike, bulk/block deals, opening gap | Not started |
| M4 | Intraday collector on the Mac (08:30–15:40 IST, every 10–15 min) | Not started |
| M5 | Morning list (08:45 IST), alerts, `GET /api/move-signal/today`, dashboard card, email | Early slice built 12-14: a read-only page of scored filings (below). Not yet the morning list. |
| M6 | Scorecard: hit rate by reason against the base rate, judged on the forward 40 sessions | Not started. The thresholds go in this page **before** any results are looked at. |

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

## Page: scored filings (early M5 slice, 2026-12-14)

- **Where:** `http://localhost:3000/move-signal.html`, linked as "Move Signal" from the dashboard and fund navigation. Start the app with `npm run dev:all`.
- **What it shows:** one row per scored filing:
  - when it was filed (IST) and the stock, tagged if it's a holding or on the watchlist;
  - the rating, and whether the news reads as good, bad or unclear;
  - the headline, linked to NSE's PDF, with the model's reason;
  - the evidence quote and plain-word flags ("Headline only — open the filing", "Quote lightly edited", "Quote not found in filing").
- **Controls:** a prompt-version selector (defaults to the most recently used), rating chips with counts, day, "my holdings & watchlist", sort, and search.
- **How it reads data:** `GET /api/move-signal/filings?prompt=<hash>` (`src/services/moveSignalService.js`) reads only the `move_signal_materiality` and `move_signal_prompts` tables, through the app's Turso client (`db` from `src/database/db.js`, loaded on first use so tests can pass a local client instead).
  - The scorer copies company, headline and `attachment_url` into its own rows, so the Node side never reads CATALAN's store, honouring the CATALAN boundary.
  - Links are shown only for https URLs on NSE hosts. NSE moved its archive from `nsearchives.nseindia.com` to `nsearchives.nseindia.in` in late 2026, and both are allowed.
  - All filing and model text is inserted as text, never as HTML.
- **Tests:** `tests/moveSignalService.test.mjs` covers missing tables, the version list and default, ordering and parsing, unsafe links, and a store without version labels.

## Storage: Turso since 2026-12-14

- **Where:** at the owner's request, results moved from the local file `move_signal/move_signal.db` to the app's Turso database, in tables prefixed `move_signal_` because that database is shared:
  - `move_signal_materiality`: the M1 results;
  - `move_signal_prompts`: the prompt version labels;
  - `move_signal_runs`: one row per run, which the daily call cap counts;
  - `move_signal_events_calendar`: M2's results meetings.
- **How it's built:** `store.py` takes any DB-API connection.
  - It uses quant_engine's Turso client when running, and `store.local()` (SQLite in memory) in tests, so the tests stay offline.
  - Rows come back as dicts from both.
  - A dry run never makes tables: `connect(create=False)` returns None when the store isn't there yet.
- **Writes:**
  - one row per filing as it's scored (each follows a model call, so a lost row would cost the call again);
  - `executemany` batches for `--recheck`;
  - batched multi-row inserts (`insert_many`) for bulk copies.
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
- **Open:**
  1. Finish the v2 validation (the second 100), report it, then the owner hand-checks 50 v2 rows.
  2. PDF text for the four holdings outside the NIFTY 500. CATALAN's `pdf_text.fetch`/`extract` can be reused in M4.
  3. M2–M6.
