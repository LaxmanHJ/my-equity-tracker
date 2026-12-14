"""M3, part one: NSE's daily files, for delivery % and bulk or block deals.

Angel One has neither, so each evening this reads three plain files from NSE's
archive site (nsearchives.nseindia.com: no API and no warm-up page):
  - MTO_DDMMYYYY.DAT, the security-wise delivery position, one file per session;
  - bulk.csv and block.csv, the latest session's deals. NSE replaces them each
    session and keeps no archive of them.
On 14 Dec 2026 NSE posted the delivery file at 16:46 IST and the deal files at
18:07 IST, so from 19:30 IST a session's files are expected. The GitHub Action
move-signal-nse.yml runs this every 2 hours, because GitHub starts scheduled
runs hours late; most runs find nothing missing and ask NSE for nothing.

Only the holdings and the watchlist (60 stocks) are kept, in Turso:
move_signal_delivery, move_signal_deals, and one row per file and session in
move_signal_nse_files, so a session without deals can be told apart from one
that was never fetched. That is about 65 rows a session. Nothing is deleted.

A delivery file missed on an earlier evening is fetched by the next run (up to
5 sessions back). A missed evening loses that session's deals, and the flags
show that session as not fetched.

Flags for the morning list (M5). They say how much, never which way:
  - delivery spike: the session's delivery % is at least 1.3 times its median
    over the 20 earlier sessions. A stock with fewer than 20 gets no flag.
    For these 60 stocks, 1.3 fired on 4.1% of stock-days in 2025-26 (about 2
    a session). 1.5 fired on 0.7%, too rarely to reach the scorecard's 30
    flags in 40 sessions. The setting may change until the scorecard window
    starts; a change is logged in the wiki.
  - bulk or block deal in the session.

History: the 20 sessions to 11 Dec 2026 are copied once, with --seed, from
the app's delivery_data table (read only), which the retired daily sync filled.

Dry run is the default: it fetches and prints, and writes nothing.

    python3 -m move_signal.nse_daily                   # dry run of the evening job
    python3 -m move_signal.nse_daily --live            # the evening job
    python3 -m move_signal.nse_daily --seed [--live]   # copy 20 sessions of history from delivery_data
    python3 -m move_signal.nse_daily --flags [--day 2026-12-14]
"""
from __future__ import annotations

import argparse
import csv
import io
import re
import statistics
import time
from collections import Counter, defaultdict
from datetime import date, datetime, time as dtime, timedelta
from email.utils import parsedate_to_datetime
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

from move_signal import sessions, store
from move_signal.results_calendar import parse_day

IST = ZoneInfo("Asia/Kolkata")
MTO_URL = "https://nsearchives.nseindia.com/archives/equities/mto/MTO_{ddmmyyyy}.DAT"
DEAL_URLS = (("bulk", "https://nsearchives.nseindia.com/content/equities/bulk.csv"),
             ("block", "https://nsearchives.nseindia.com/content/equities/block.csv"))
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")      # as quant_engine's backfills
FILES_READY_AT = dtime(19, 30)    # IST: from then on, a session's files are expected
MARKET_CLOSE = dtime(15, 30)
PAUSE_SECONDS = 3.0               # between requests to NSE
CATCH_UP_SESSIONS = 5
HISTORY_SESSIONS = 20
SPIKE_RATIO = 1.3
SERIES = "EQ"
NSE_SOURCE = "nse_mto"
COPY_SOURCE = "delivery_data"
KINDS = ("delivery", "bulk", "block")

DELIVERY_UPSERT = ("ON CONFLICT (symbol, trade_date) DO UPDATE SET traded_qty = excluded.traded_qty, "
                   "delivery_qty = excluded.delivery_qty, delivery_pct = excluded.delivery_pct, "
                   "source = excluded.source, fetched_at = excluded.fetched_at")
FILE_UPSERT = ("ON CONFLICT (kind, session_date) DO UPDATE SET fetched_at = excluded.fetched_at, "
               "rows_in_file = excluded.rows_in_file, rows_kept = excluded.rows_kept, note = excluded.note")
FILE_KEEP = "ON CONFLICT (kind, session_date) DO NOTHING"

Fetched = Optional[Tuple[str, Optional[datetime]]]   # (text, when NSE posted it, IST); None: no such file


class NSERefused(RuntimeError):
    """NSE answered 403 or 429. Stop; the plan's politeness rule says back off."""


# ── Sessions ─────────────────────────────────────────────────────────────────

def files_session(now: datetime, hol: sessions.Holidays) -> date:
    """The latest session whose files NSE should have posted by `now` (IST)."""
    d = now.date()
    if sessions.is_session(d, hol) and now.time() >= FILES_READY_AT:
        return d
    return sessions.last_sessions(d - timedelta(days=1), 1, hol)[0]


def session_posted(posted: datetime, hol: sessions.Holidays) -> date:
    """The session a file posted at `posted` (IST) belongs to: that day when it
    went up after a session's close, otherwise the session before."""
    d = posted.date()
    if sessions.is_session(d, hol) and posted.time() >= MARKET_CLOSE:
        return d
    return sessions.last_sessions(d - timedelta(days=1), 1, hol)[0]


# ── Fetching and parsing ─────────────────────────────────────────────────────

def _http():
    import requests
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "*/*"})
    return s


def fetch_file(url: str, session) -> Fetched:
    """One GET. None when NSE has no such file (404: not posted yet, or no session that day)."""
    r = session.get(url, timeout=30)
    if r.status_code == 404:
        return None
    if r.status_code in (403, 429):
        raise NSERefused(f"NSE answered HTTP {r.status_code} for {url}; not retrying. Try again later.")
    r.raise_for_status()
    posted = None
    if r.headers.get("Last-Modified"):
        try:
            posted = parsedate_to_datetime(r.headers["Last-Modified"]).astimezone(IST)
        except (TypeError, ValueError):
            posted = None
    return r.text, posted


class Fetcher:
    """Fetches files one after another, PAUSE_SECONDS apart."""

    def __init__(self, session=None, pause: Callable[[float], None] = time.sleep):
        self.session, self.pause, self.calls = session, pause, 0

    def __call__(self, url: str) -> Fetched:
        if self.calls:
            self.pause(PAUSE_SECONDS)
        self.calls += 1
        if self.session is None:
            self.session = _http()
        return fetch_file(url, self.session)


TRADE_DATE_RE = re.compile(r"Trade Date\s*<\s*(\d{1,2}-[A-Za-z]{3}-\d{4})\s*>")
MTO_HEADER_RE = re.compile(r"^10,MTO,(\d{8}),", re.M)


def parse_mto(text: str) -> Tuple[Optional[str], List[Dict]]:
    """(the trade date the file states, its EQ-series rows). Data rows are
    20,serial,symbol,series,traded,deliverable,% (the header omits the series)."""
    day = None
    m = TRADE_DATE_RE.search(text)
    if m:
        day = parse_day(m.group(1))
    else:
        m = MTO_HEADER_RE.search(text)
        if m:
            day = datetime.strptime(m.group(1), "%d%m%Y").date().isoformat()
    rows = []
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 7 or parts[0] != "20" or parts[3] != SERIES:
            continue
        try:
            rows.append({"symbol": parts[2].upper(), "traded_qty": int(parts[4]),
                         "delivery_qty": int(parts[5]), "delivery_pct": float(parts[6])})
        except ValueError:
            continue
    return day, rows


DEAL_COLUMNS = {"trade_date": "date", "symbol": "symbol", "client_name": "client name", "side": "buy/sell",
                "quantity": "quantity traded", "price": "trade price"}


def _number(value: str, kind: Callable = float):
    return kind(str(value).replace(",", "").strip())


def parse_deals(text: str) -> List[Dict]:
    """The deals in bulk.csv or block.csv. On a day without deals NSE writes one
    'NO RECORDS' row, which gives an empty list. A changed header raises."""
    reader = csv.reader(io.StringIO(text))
    header = [h.strip().lower() for h in next(reader, [])]
    idx = {}
    for key, prefix in DEAL_COLUMNS.items():
        hit = [i for i, h in enumerate(header) if h.startswith(prefix)]
        if not hit:
            if "no records" in text.lower():
                return []
            raise ValueError(f"NSE's deal file has no '{prefix}' column; its header is {header}")
        idx[key] = hit[0]
    deals = []
    for row in reader:
        if len(row) <= max(idx.values()):
            continue
        day = parse_day(row[idx["trade_date"]])
        if day is None:
            continue
        try:
            deals.append({"trade_date": day, "symbol": row[idx["symbol"]].strip().upper(),
                          "client_name": row[idx["client_name"]].strip(),
                          "side": row[idx["side"]].strip().upper(),
                          "quantity": _number(row[idx["quantity"]], int),
                          "price": _number(row[idx["price"]])})
        except ValueError:
            continue
    return deals


# ── The evening job ──────────────────────────────────────────────────────────

def _scope() -> Set[str]:
    from move_signal.materiality import scope
    return set(scope(include_universe=False))


def stored_sessions(conn: Optional[store.Conn], kind: str) -> List[str]:
    if conn is None or not store.has_table(conn, store.NSE_FILES):
        return []
    return [r["session_date"] for r in store.query(
        conn, f"SELECT session_date FROM {store.NSE_FILES} WHERE kind = ? ORDER BY session_date", (kind,))]


def run(*, live: bool = False, conn: Optional[store.Conn] = None, now: Optional[datetime] = None,
        hol: Optional[sessions.Holidays] = None, symbols: Optional[Iterable[str]] = None,
        fetch: Optional[Callable[[str], Fetched]] = None, names: bool = True,
        out: Callable[[str], None] = print) -> Dict:
    """The evening job. names=False prints counts only, never a stock: the
    GitHub Action's log is public, and our stocks include the holdings."""
    now = now or datetime.now(IST)
    hol = hol or sessions.load()
    symbols = _scope() if symbols is None else {s.upper() for s in symbols}
    conn = store.turso() if conn is None else conn        # a dry run only reads from it
    fetch = fetch or Fetcher()
    stamp = now.isoformat(timespec="seconds")
    target = files_session(now, hol)

    have = stored_sessions(conn, "delivery")
    latest = have[-1] if have else None
    recent = sessions.last_sessions(target, CATCH_UP_SESSIONS, hol)
    want = [d for d in recent if (d.isoformat() > latest if latest else d == target)]
    deal_kinds = [(k, u) for k, u in DEAL_URLS if target.isoformat() not in stored_sessions(conn, k)]

    out(f"move_signal M3 — NSE daily files for {len(symbols)} stocks; latest session with files: {target}")
    if not hol.covers(target):
        out(f"  note: no NSE holiday list for {target.year}, so weekdays count as sessions")
    if latest:
        after = sessions.next_sessions(date.fromisoformat(latest) + timedelta(days=1), 1, hol)[0]
        if after < recent[0]:
            out(f"  note: delivery files from {after} to before {recent[0]} are missing, "
                f"older than the {CATCH_UP_SESSIONS}-session catch-up")
    summary: Dict = {"session": target.isoformat(), "dry_run": not live, "delivery": {}, "deals": {},
                     "stopped": None}
    if not want and not deal_kinds:
        out(f"  nothing to fetch: {target} is already stored")
        return summary

    delivery_rows: List[Tuple] = []
    deal_rows: List[Tuple] = []
    file_rows: List[Tuple] = []
    try:
        for d in want:
            got = fetch(MTO_URL.format(ddmmyyyy=d.strftime("%d%m%Y")))
            if got is None:
                out(f"  delivery {d}: not posted (404)")
                summary["delivery"][d.isoformat()] = "not posted"
                continue
            day, rows = parse_mto(got[0])
            if day != d.isoformat():
                out(f"  delivery {d}: the file is dated {day}; not saved")
                summary["delivery"][d.isoformat()] = f"dated {day}"
                continue
            kept = [r for r in rows if r["symbol"] in symbols]
            missing = sorted(symbols - {r["symbol"] for r in kept})
            note = f"no {SERIES} row for {', '.join(missing)}" if missing else None
            shown = note if names else f"{len(missing)} of our stocks have no {SERIES} row"
            out(f"  delivery {d}: {len(rows):,} {SERIES} rows in the file, {len(kept)} kept"
                + (f"; {shown}" if missing else ""))
            delivery_rows += [(r["symbol"], day, r["traded_qty"], r["delivery_qty"], r["delivery_pct"],
                               NSE_SOURCE, stamp) for r in kept]
            file_rows.append(("delivery", day, stamp, len(rows), len(kept), note))
            summary["delivery"][day] = len(kept)

        for kind, url in deal_kinds:
            got = fetch(url)
            if got is None:
                out(f"  {kind}: not posted (404)")
                summary["deals"][kind] = "not posted"
                continue
            text, posted = got
            deals = parse_deals(text)
            by_day = defaultdict(list)
            for x in deals:
                by_day[x["trade_date"]].append(x)
            if not by_day:
                day = (session_posted(posted, hol) if posted else target).isoformat()
                note = "no deals" + ("" if posted else "; session taken from the fetch time")
                file_rows.append((kind, day, stamp, 0, 0, note))
                out(f"  {kind} {day}: no deals in the file")
                summary["deals"][kind] = {day: 0}
                continue
            if target.isoformat() not in by_day:
                out(f"  {kind}: NSE's file is for {', '.join(sorted(by_day))}, not {target}")
            summary["deals"][kind] = {}
            for day, xs in sorted(by_day.items()):
                kept = [x for x in xs if x["symbol"] in symbols]
                out(f"  {kind} {day}: {len(xs)} deals in the file, {len(kept)} for our stocks")
                for x in kept if names else ():
                    out(f"    {x['symbol']}: {x['side']} {x['quantity']:,} at {x['price']:,.2f} ({x['client_name']})")
                deal_rows += [(day, x["symbol"], kind, x["client_name"], x["side"], x["quantity"], x["price"], stamp)
                              for x in kept]
                file_rows.append((kind, day, stamp, len(xs), len(kept), None))
                summary["deals"][kind][day] = len(kept)
    except NSERefused as exc:
        out(f"  stopped: {exc}")
        summary["stopped"] = str(exc)

    if not live:
        out("  dry run: nothing written. Add --live to save.")
        return summary
    if file_rows:
        store.ensure_schema(conn)
        store.insert_many(conn, store.DELIVERY, store.DELIVERY_COLS, delivery_rows, on_conflict=DELIVERY_UPSERT)
        store.insert_many(conn, store.DEALS, store.DEAL_COLS, deal_rows)
        store.insert_many(conn, store.NSE_FILES, store.NSE_FILE_COLS, file_rows, on_conflict=FILE_UPSERT)
    out(f"  saved {len(delivery_rows)} delivery rows, {len(deal_rows)} deals and {len(file_rows)} file records")
    return {**summary, "saved": {"delivery": len(delivery_rows), "deals": len(deal_rows), "files": len(file_rows)}}


# ── History copied once from delivery_data ───────────────────────────────────

def seed(*, live: bool = False, conn: Optional[store.Conn] = None, symbols: Optional[Iterable[str]] = None,
         hol: Optional[sessions.Holidays] = None, now: Optional[datetime] = None,
         out: Callable[[str], None] = print) -> Dict:
    """Copy the latest 20 sessions of delivery history for our stocks from the
    app's delivery_data table (read only). Rows already in our table win."""
    now = now or datetime.now(IST)
    hol = hol or sessions.load()
    syms = sorted(_scope() if symbols is None else {s.upper() for s in symbols})
    conn = store.turso() if conn is None else conn
    ph = ", ".join("?" * len(syms))
    days = sorted(r["date"] for r in store.query(
        conn, f"SELECT DISTINCT date FROM delivery_data WHERE symbol IN ({ph}) ORDER BY date DESC "
              f"LIMIT {HISTORY_SESSIONS}", syms))
    if not days:
        out("move_signal M3 — delivery_data has no rows for these stocks; nothing to copy")
        return {"sessions": 0, "rows": 0, "dry_run": not live}
    rows = store.query(conn, f"SELECT symbol, date, traded_qty, delivery_qty, delivery_pct FROM delivery_data "
                             f"WHERE symbol IN ({ph}) AND date >= ? AND date <= ? ORDER BY date, symbol",
                       (*syms, days[0], days[-1]))
    per_day = Counter(r["date"] for r in rows)
    expected = [d.isoformat() for d in sessions.last_sessions(date.fromisoformat(days[-1]), len(days), hol)]
    out(f"move_signal M3 — delivery history from delivery_data: {len(days)} sessions, {days[0]} to {days[-1]}, "
        f"{len(rows):,} rows for {len(syms)} stocks")
    gaps = sorted(set(expected) - set(days))
    if gaps:
        out(f"  sessions missing from delivery_data in that span: {', '.join(gaps)}")
    thin = {d: n for d, n in sorted(per_day.items()) if n < len(syms)}
    if thin:
        out(f"  sessions with fewer than {len(syms)} stocks: {thin}")
    summary = {"sessions": len(days), "first": days[0], "last": days[-1], "rows": len(rows), "gaps": gaps,
               "dry_run": not live}
    if not live:
        out("  dry run: nothing written. Add --live to copy.")
        return summary
    store.ensure_schema(conn)
    stamp = now.isoformat(timespec="seconds")
    store.insert_many(conn, store.DELIVERY, store.DELIVERY_COLS,
                      [(r["symbol"], r["date"], r["traded_qty"], r["delivery_qty"], r["delivery_pct"],
                        COPY_SOURCE, stamp) for r in rows])
    store.insert_many(conn, store.NSE_FILES, store.NSE_FILE_COLS,
                      [("delivery", d, stamp, None, per_day[d], "copied from delivery_data") for d in days],
                      on_conflict=FILE_KEEP)
    out(f"  copied {len(rows):,} rows into {store.DELIVERY}")
    return summary


# ── Flags ────────────────────────────────────────────────────────────────────

def flags(conn: store.Conn, day: date, symbols: Iterable[str]) -> Dict:
    """Delivery-spike and deal flags for one session, per stock, plus which of
    that session's files are stored. delivery_spike is None when the stock has
    no row that session or fewer than 20 earlier sessions."""
    syms = sorted({s.upper() for s in symbols})
    d = day.isoformat()
    res: Dict = {"session": d, "files": {}, "stocks": {s: {"delivery_pct": None, "median_20": None, "ratio": None,
                                                           "delivery_spike": None, "deals": []} for s in syms}}
    if not syms or not store.has_table(conn, store.NSE_FILES):
        return res
    res["files"] = {r["kind"]: {"rows_kept": r["rows_kept"], "note": r["note"]} for r in store.query(
        conn, f"SELECT kind, rows_kept, note FROM {store.NSE_FILES} WHERE session_date = ?", (d,))}
    ph = ", ".join("?" * len(syms))
    since = (day - timedelta(days=3 * HISTORY_SESSIONS)).isoformat()    # 20 sessions fit in about 30 days
    hist = defaultdict(list)
    for r in store.query(conn, f"SELECT symbol, trade_date, delivery_pct FROM {store.DELIVERY} "
                               f"WHERE symbol IN ({ph}) AND trade_date >= ? AND trade_date <= ? ORDER BY trade_date",
                         (*syms, since, d)):
        hist[r["symbol"]].append(r)
    for s in syms:
        rows = hist.get(s, [])
        today = next((r["delivery_pct"] for r in rows if r["trade_date"] == d), None)
        earlier = [r["delivery_pct"] for r in rows if r["trade_date"] < d and r["delivery_pct"] is not None]
        earlier = earlier[-HISTORY_SESSIONS:]
        e = res["stocks"][s]
        if today is None:
            continue
        e["delivery_pct"] = today
        if len(earlier) < HISTORY_SESSIONS:
            continue
        med = statistics.median(earlier)
        e["median_20"] = med
        if med > 0:
            ratio = today / med
            e["ratio"] = round(ratio, 3)
            e["delivery_spike"] = ratio >= SPIKE_RATIO
    for r in store.query(conn, f"SELECT * FROM {store.DEALS} WHERE trade_date = ? AND symbol IN ({ph}) "
                               f"ORDER BY symbol, deal_type, side", (d, *syms)):
        res["stocks"][r["symbol"]]["deals"].append(
            {k: r[k] for k in ("deal_type", "side", "quantity", "price", "client_name")})
    return res


def print_flags(res: Dict, out: Callable[[str], None] = print) -> None:
    out(f"move_signal M3 — NSE file flags for {res['session']}")
    for kind in KINDS:
        f = res["files"].get(kind)
        out(f"  {kind} file: " + ("not fetched" if f is None else
                                  f"{f['rows_kept']} rows for our stocks" + (f" ({f['note']})" if f["note"] else "")))
    stocks = res["stocks"]
    spikes = sorted(((s, e) for s, e in stocks.items() if e["delivery_spike"]), key=lambda x: -x[1]["ratio"])
    short = [s for s, e in stocks.items() if e["delivery_pct"] is not None and e["median_20"] is None]
    out(f"  delivery spikes (at least {SPIKE_RATIO} times the 20-session median): {len(spikes)}")
    for s, e in spikes:
        out(f"    {s}: {e['delivery_pct']:.1f}% against {e['median_20']:.1f}% ({e['ratio']:.2f}x)")
    if short:
        out(f"  fewer than {HISTORY_SESSIONS} earlier sessions, so not checked: {', '.join(short)}")
    deals = [(s, x) for s, e in stocks.items() for x in e["deals"]]
    out(f"  bulk or block deals: {len(deals)}")
    for s, x in deals:
        out(f"    {s}: {x['deal_type']} {x['side']} {x['quantity']:,} at {x['price']:,.2f} ({x['client_name']})")


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="M3: NSE's daily delivery and deal files (dry run by default)")
    ap.add_argument("--live", action="store_true", help="save to Turso")
    ap.add_argument("--dry-run", action="store_true", help="print only; the default")
    ap.add_argument("--seed", action="store_true", help="copy 20 sessions of delivery history from delivery_data")
    ap.add_argument("--flags", action="store_true", help="print one session's delivery and deal flags")
    ap.add_argument("--day", type=date.fromisoformat, help="the session for --flags; default: the latest with files")
    ap.add_argument("--counts-only", action="store_true",
                    help="print counts, never a stock (for the public GitHub log)")
    args = ap.parse_args(argv)
    live = args.live and not args.dry_run
    if args.seed:
        seed(live=live)
    elif args.flags:
        day = args.day or files_session(datetime.now(IST), sessions.load())
        print_flags(flags(store.turso(), day, _scope()))
    elif run(live=live, names=not args.counts_only).get("stopped"):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
