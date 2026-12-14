"""M2 — results calendar: which stocks report results in the next 3 trading days.

Results days are the most dependable big-move days. NSE's event calendar
(/api/event-calendar) lists board meetings with their purpose; this keeps the
ones that will approve financial results, one row per stock and meeting day,
in Turso (move_signal_events_calendar). Each row keeps the time it was FIRST
seen (fetched_at), so daily runs measure how far ahead each date was known,
and the time it was last seen, so a moved or cancelled meeting drops out of
the "soon" list.

One NSE request per run, through CATALAN's session (warm-up and cookies), with
no retry on 403 or 429. Results broadcasts, the ground truth for the pass
test, are kept current in Turso's earnings_events with backfill_earnings.py's
fetch code, one month and source at a time.

Dry run is the default everywhere: it fetches and prints, and writes nothing.

    python3 -m move_signal.results_calendar                     # dry run: today to 60 days ahead
    python3 -m move_signal.results_calendar --live              # save to Turso (the daily job)
    python3 -m move_signal.results_calendar --soon              # results in the next 3 trading days
    python3 -m move_signal.results_calendar --refresh-results [--live]   # earnings_events, from its last day
    python3 -m move_signal.results_calendar --check-coverage --from 2026-10-01 --to 2026-11-30
    python3 -m move_signal.results_calendar --check-lead --from 2027-01-01 --to 2027-02-28

Pass test, as the owner agreed on 2026-12-14 (the plan's single test needs
the calendar as it stood before each meeting, which NSE doesn't keep):
  1. coverage, now: for at least 90% of last season's NIFTY 500 results in
     earnings_events, the calendar lists a results meeting on the results day
     (or up to 2 days before it: overnight broadcasts, two-day meetings);
  2. notice, in the January–February 2027 season: for at least 90%, the
     meeting was first seen at least 2 days before the broadcast.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from zoneinfo import ZoneInfo

from move_signal import config, sessions, store

IST = ZoneInfo("Asia/Kolkata")
EVENT_CALENDAR_URL = "https://www.nseindia.com/api/event-calendar"
RESULTS_RE = re.compile(r"financial\s+result", re.I)
SOON_SESSIONS = 3            # "results in the next 3 sessions"
FETCH_DAYS_AHEAD = 60        # results meetings are announced days to weeks ahead
STALE_AFTER_HOURS = 48       # a meeting not seen by a fetch in this long has moved or been dropped
MATCH_DAYS = 2               # a broadcast up to 2 days after the meeting day still matches it
PASS_SHARE = 0.90
MIN_NOTICE_DAYS = 2

UPSERT = ("ON CONFLICT (symbol, event_date) DO UPDATE SET purpose = excluded.purpose, "
          "description = excluded.description, company = excluded.company, scope = excluded.scope, "
          "last_seen_at = excluded.last_seen_at")      # fetched_at is never updated: it is the first sighting


class NSERefused(RuntimeError):
    """NSE answered 403 or 429. Stop; the plan's politeness rule says back off."""


# ── Fetching and parsing ─────────────────────────────────────────────────────

def parse_day(value) -> Optional[str]:
    """'01-Oct-2026' (NSE) -> '2026-10-01'."""
    for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value).strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None


def fetch_calendar(frm: date, to: date, session=None) -> List[Dict]:
    """One request to NSE's event calendar for [frm, to]."""
    from catalan.data.collect_daily import nse_session
    s = session or nse_session()
    r = s.get(EVENT_CALENDAR_URL, timeout=30, params={
        "index": "equities", "from_date": frm.strftime("%d-%m-%Y"), "to_date": to.strftime("%d-%m-%Y")})
    if r.status_code in (403, 429):
        raise NSERefused(f"NSE answered HTTP {r.status_code}; not retrying. Try again later.")
    r.raise_for_status()
    data = r.json()
    return data if isinstance(data, list) else data.get("data", [])


def results_meetings(raw: Iterable[Dict], scope_map: Dict[str, Sequence[str]]) -> List[Dict]:
    """Board meetings whose purpose or description mentions financial results,
    one per stock and day, each tagged with why it is in scope ([] = not)."""
    out: Dict[Tuple[str, str], Dict] = {}
    for r in raw:
        symbol = str(r.get("symbol") or "").strip().upper()
        day = parse_day(r.get("date"))
        purpose = str(r.get("purpose") or "").strip()
        description = str(r.get("bm_desc") or "").strip()
        if not (symbol and day and RESULTS_RE.search(f"{purpose} {description}")):
            continue
        out[(symbol, day)] = {"symbol": symbol, "event_date": day, "purpose": purpose or "Financial Results",
                              "description": description or None,
                              "company": str(r.get("company") or "").strip() or None,
                              "scope": list(scope_map.get(symbol, ()))}
    return sorted(out.values(), key=lambda m: (m["event_date"], m["symbol"]))


def known(conn: Optional[store.Conn], frm: str, to: str) -> Set[Tuple[str, str]]:
    if conn is None or not store.has_table(conn, store.CALENDAR):
        return set()
    return {(r["symbol"], r["event_date"]) for r in store.query(
        conn, f"SELECT symbol, event_date FROM {store.CALENDAR} WHERE event_date >= ? AND event_date <= ?", (frm, to))}


def save_meetings(conn: store.Conn, meetings: Sequence[Dict], seen_at: str) -> int:
    rows = [(m["symbol"], m["event_date"], m["purpose"], m["description"], m["company"],
             json.dumps(m["scope"]), seen_at, seen_at) for m in meetings]
    return store.insert_many(conn, store.CALENDAR, store.CALENDAR_COLS, rows, on_conflict=UPSERT)


def _scope() -> Dict[str, Tuple[str, ...]]:
    from move_signal.materiality import scope
    return scope(include_universe=True)


LIVE_SOURCE = "event_calendar"          # a fetch from NSE; only these count as "last fetched"
FILE_SOURCE = "event_calendar_file"     # a saved response loaded with --from-file


def run(frm: date, to: date, *, live: bool = False, conn: Optional[store.Conn] = None,
        raw: Optional[List[Dict]] = None, scope_map: Optional[Dict[str, Sequence[str]]] = None,
        now: Optional[datetime] = None, source: str = LIVE_SOURCE, out: Callable[[str], None] = print) -> Dict:
    now = now or datetime.now(IST)
    scope_map = _scope() if scope_map is None else scope_map
    raw = fetch_calendar(frm, to) if raw is None else raw
    meetings = results_meetings(raw, scope_map)
    conn = store.turso() if conn is None else conn       # a dry run only reads from it
    seen = known(conn, meetings[0]["event_date"], meetings[-1]["event_date"]) if meetings else set()
    new = [m for m in meetings if (m["symbol"], m["event_date"]) not in seen]
    tags = defaultdict(int)
    for m in meetings:
        for t in m["scope"] or ["outside scope"]:
            tags[t] += 1
    out(f"move_signal M2 — event calendar {frm} to {to}: {len(raw)} board meetings, "
        f"{len(meetings)} for results ({len(new)} not seen before)")
    out(f"  by scope: {dict(tags)}")
    summary = {"dry_run": not live, "board_meetings": len(raw), "results_meetings": len(meetings),
               "new": len(new), "by_scope": dict(tags)}
    if not live:
        out("  dry run: nothing written. Add --live to save.")
        return summary
    store.ensure_schema(conn)
    seen_at = now.isoformat(timespec="seconds")
    save_meetings(conn, meetings, seen_at)
    store.insert_many(conn, store.FETCHES, store.FETCH_COLS,
                      [(source, seen_at, frm.isoformat(), to.isoformat(), len(raw), len(meetings))])
    out(f"  saved {len(meetings)} meetings to {store.CALENDAR}")
    return {**summary, "saved": len(meetings)}


# ── Results in the next few sessions ─────────────────────────────────────────

def soon(conn: store.Conn, today: date, *, hol: Optional[sessions.Holidays] = None, n: int = SOON_SESSIONS,
         now: Optional[datetime] = None) -> Dict:
    """In-scope results meetings from today to the nth trading day ahead.
    Weekend meetings in that span count: their results trade in the next session."""
    hol = hol or sessions.load()
    now = now or datetime.now(IST)
    days = sessions.next_sessions(today, n, hol)
    base = {"sessions": [d.isoformat() for d in days],
            "holidays_unknown_for": sorted({d.year for d in days if not hol.covers(d)})}
    if not (store.has_table(conn, store.CALENDAR) and store.has_table(conn, store.FETCHES)):
        return {**base, "available": False, "last_fetch": None, "stale": True, "meetings": []}
    last_fetch = store.query(conn, f"SELECT MAX(fetched_at) AS t FROM {store.FETCHES} WHERE source = ?",
                             (LIVE_SOURCE,))[0]["t"]
    cutoff = (now - timedelta(hours=STALE_AFTER_HOURS)).isoformat(timespec="seconds")
    rows = store.query(conn, f"SELECT * FROM {store.CALENDAR} WHERE event_date >= ? AND event_date <= ? "
                             f"AND last_seen_at >= ? ORDER BY event_date, symbol",
                       (today.isoformat(), days[-1].isoformat(), cutoff))
    meetings = [{**r, "scope": json.loads(r["scope"] or "[]")} for r in rows]
    return {**base, "available": last_fetch is not None, "last_fetch": last_fetch,
            "stale": last_fetch is None or last_fetch < cutoff,
            "meetings": [m for m in meetings if m["scope"]]}


# ── Results broadcasts (ground truth) ────────────────────────────────────────

def refresh_results(*, live: bool = False, conn: Optional[store.Conn] = None, since: Optional[date] = None,
                    until: Optional[date] = None, pause: float = 3.0, rows: Optional[List[Dict]] = None,
                    save_to: Optional[Path] = None, out: Callable[[str], None] = print) -> Dict:
    """Bring Turso's earnings_events up to date with backfill_earnings.py's
    fetchers, one month and source at a time with a pause between requests.
    INSERT OR IGNORE on the table's own unique key, so overlaps add nothing.
    A dry run can save what it fetched (save_to) so the live run inserts
    those rows (rows=...) without asking NSE again."""
    from quant_engine.data import backfill_earnings as be
    conn = conn if conn is not None else store.turso()
    last = store.query(conn, "SELECT MAX(broadcast_ts) AS t FROM earnings_events")[0]["t"]
    start = since or (date.fromisoformat(last[:10]) - timedelta(days=7))
    end = until or datetime.now(IST).date()
    if rows is None:
        session = be._session()
        rows = []
        for frm, to in be._month_chunks(start, end):
            for name, fetch in (("integrated", be._fetch_month_integrated), ("legacy", be._fetch_month)):
                got = fetch(session, frm, to)
                out(f"  {frm:%Y-%m} {name}: {len(got)} broadcasts")
                rows.extend(got)
                time.sleep(pause)
    out(f"earnings_events: latest broadcast {last}; {len(rows)} broadcasts fetched from {start} to {end}")
    if not live:
        if save_to is not None:
            save_to.parent.mkdir(parents=True, exist_ok=True)
            save_to.write_text(json.dumps(rows), encoding="utf-8")
            out(f"  saved them to {save_to}. To add them without asking NSE again:")
            out(f"  python3 -m move_signal.results_calendar --refresh-results --from-file {save_to} --live")
        out("  dry run: nothing written to Turso.")
        return {"dry_run": True, "fetched": len(rows), "from": start.isoformat(), "to": end.isoformat()}
    before = store.count(conn, "earnings_events")
    store.insert_many(conn, "earnings_events", be.INSERT_COLS, [tuple(r[c] for c in be.INSERT_COLS) for r in rows])
    after = store.count(conn, "earnings_events")
    out(f"  earnings_events: {before} -> {after} rows")
    return {"dry_run": False, "fetched": len(rows), "added": after - before}


# ── Pass test ────────────────────────────────────────────────────────────────

def _universe() -> Set[str]:
    from catalan.data.universe import study_universe
    return set(study_universe())


def check(conn: store.Conn, frm: date, to: date, *, notice: bool = False, universe: Optional[Set[str]] = None,
          period_end: Optional[str] = None, out: Callable[[str], None] = print) -> Dict:
    """Part 1 (notice=False): share of NIFTY 500 results in earnings_events,
    broadcast in [frm, to], that the calendar listed. Part 2 (notice=True):
    share whose meeting was first seen at least MIN_NOTICE_DAYS before the
    broadcast. A result is a stock's first broadcast for a quarter end."""
    universe = _universe() if universe is None else universe
    sql = ("SELECT symbol, COALESCE(period_end, '') AS period_end, MIN(broadcast_ts) AS first_ts "
           "FROM earnings_events WHERE broadcast_ts >= ? AND broadcast_ts < ?"
           + (" AND period_end = ?" if period_end else "") + " GROUP BY symbol, COALESCE(period_end, '')")
    params = [frm.isoformat(), (to + timedelta(days=1)).isoformat()] + ([period_end] if period_end else [])
    results = [r for r in store.query(conn, sql, params) if r["symbol"] in universe]
    meetings: Dict[str, Dict[str, str]] = defaultdict(dict)
    for m in store.query(conn, f"SELECT symbol, event_date, fetched_at FROM {store.CALENDAR} "
                               f"WHERE event_date >= ? AND event_date <= ?",
                         ((frm - timedelta(days=MATCH_DAYS)).isoformat(), to.isoformat())):
        meetings[m["symbol"]][m["event_date"]] = m["fetched_at"]
    hits, misses = 0, []
    for r in sorted(results, key=lambda r: r["first_ts"]):
        day = date.fromisoformat(r["first_ts"][:10])
        match = next(((day - timedelta(days=k)).isoformat() for k in range(MATCH_DAYS + 1)
                      if (day - timedelta(days=k)).isoformat() in meetings[r["symbol"]]), None)
        if match is None:
            misses.append(f"{r['symbol']} {r['first_ts']} (not in calendar)")
            continue
        if notice:
            first_seen = date.fromisoformat(meetings[r["symbol"]][match][:10])
            if (day - first_seen).days < MIN_NOTICE_DAYS:
                misses.append(f"{r['symbol']} {r['first_ts']} (first seen {first_seen})")
                continue
        hits += 1
    share = hits / len(results) if results else 0.0
    what = f"first seen {MIN_NOTICE_DAYS}+ days ahead" if notice else "listed in the calendar"
    out(f"{len(results)} NIFTY 500 results broadcast {frm} to {to}"
        + (f" for quarter end {period_end}" if period_end else "")
        + f": {hits} {what} = {share:.1%} (bar {PASS_SHARE:.0%}) -> {'PASS' if share >= PASS_SHARE else 'FAIL'}")
    for m in misses[:15]:
        out(f"  miss: {m}")
    if len(misses) > 15:
        out(f"  ... and {len(misses) - 15} more")
    return {"results": len(results), "hits": hits, "share": share, "passed": bool(results) and share >= PASS_SHARE,
            "misses": misses}


# ── CLI ──────────────────────────────────────────────────────────────────────

def _day(s: str) -> date:
    return date.fromisoformat(s)


def _print_soon(res: Dict) -> None:
    print(f"results in the next {SOON_SESSIONS} trading days ({', '.join(res['sessions'])}); "
          f"calendar last fetched {res['last_fetch'] or 'never'}" + ("  ** STALE **" if res["stale"] else ""))
    if res["holidays_unknown_for"]:
        print(f"  note: NSE holidays for {res['holidays_unknown_for']} not loaded; counting weekdays only")
    by_day: Dict[str, List[str]] = defaultdict(list)
    for m in res["meetings"]:
        mine = [t for t in m["scope"] if t in ("holding", "watchlist")]
        by_day[m["event_date"]].append(m["symbol"] + (f" ({'/'.join(mine)})" if mine else ""))
    for day, syms in sorted(by_day.items()):
        print(f"  {date.fromisoformat(day):%a %d %b}: {len(syms)} — {', '.join(syms)}")
    if not by_day:
        print("  none in scope")


def main(argv: Optional[Sequence[str]] = None) -> None:
    today = datetime.now(IST).date()
    ap = argparse.ArgumentParser(description="M2: results calendar (dry run by default)")
    ap.add_argument("--from", dest="frm", type=_day, help="first day (default: today)")
    ap.add_argument("--to", type=_day, help=f"last day (default: today + {FETCH_DAYS_AHEAD})")
    ap.add_argument("--live", action="store_true", help="write to Turso")
    ap.add_argument("--dry-run", action="store_true", help="the default; listed for clarity")
    ap.add_argument("--from-file", type=Path, help="use a saved event-calendar response instead of asking NSE")
    ap.add_argument("--soon", action="store_true", help=f"results in the next {SOON_SESSIONS} trading days")
    ap.add_argument("--refresh-results", action="store_true", help="bring earnings_events up to date")
    ap.add_argument("--check-coverage", action="store_true", help="pass test part 1 over --from/--to")
    ap.add_argument("--check-lead", action="store_true", help="pass test part 2 over --from/--to")
    ap.add_argument("--period-end", help="with a check: only this quarter end, e.g. 2026-09-30")
    args = ap.parse_args(argv)
    live = args.live and not args.dry_run
    frm = args.frm or today
    to = args.to or (today + timedelta(days=FETCH_DAYS_AHEAD))
    if args.soon:
        _print_soon(soon(store.turso(), today))
    elif args.refresh_results:
        rows = json.loads(args.from_file.read_text(encoding="utf-8")) if args.from_file else None
        save_to = None if (live or rows is not None) else config.REVIEW_DIR / f"earnings_refresh_{today}.json"
        refresh_results(live=live, since=args.frm, until=args.to, rows=rows, save_to=save_to)
    elif args.check_coverage or args.check_lead:
        if not (args.frm and args.to):
            ap.error("a check needs --from and --to")
        check(store.turso(), args.frm, args.to, notice=args.check_lead, period_end=args.period_end)
    else:
        raw = None
        if args.from_file:
            data = json.loads(args.from_file.read_text(encoding="utf-8"))
            raw = data if isinstance(data, list) else data.get("data", [])
        run(frm, to, live=live, raw=raw, source=FILE_SOURCE if args.from_file else LIVE_SOURCE)


if __name__ == "__main__":
    main()
