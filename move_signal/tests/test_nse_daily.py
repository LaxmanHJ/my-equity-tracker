"""Offline tests for M3's NSE daily files: fixture text, a fake fetch, and SQLite."""
from __future__ import annotations

from datetime import date, datetime

import pytest

from move_signal import nse_daily as N, sessions, store

IST = N.IST
HOL = sessions.Holidays(frozenset({"2026-12-25"}), frozenset({2026}))
WATCH = {"AAA", "BBB"}
EVENING = datetime(2026, 12, 14, 20, 0, tzinfo=IST)       # a Monday, after NSE posted the files
POSTED = datetime(2026, 12, 14, 18, 7, tzinfo=IST)
BULK_URL, BLOCK_URL = (u for _, u in N.DEAL_URLS)


def mto_url(d: date) -> str:
    return N.MTO_URL.format(ddmmyyyy=d.strftime("%d%m%Y"))


def mto_text(d: date, rows=(("AAA", 1000, 600, 60.0), ("BBB", 2000, 500, 25.0), ("ZZZ", 100, 50, 50.0)),
             trade_date_line: bool = True) -> str:
    """NSE's layout: the header names no series column, but the data rows have one."""
    lines = ["Security Wise Delivery Position - Compulsory Rolling Settlement",
             f"10,MTO,{d:%d%m%Y},1859450084,0003538"]
    if trade_date_line:
        lines.append(f"Trade Date <{d.strftime('%d-%b-%Y').upper()}>,Settlement Type <N>")
    lines.append("Record Type,Sr No,Name of Security,Quantity Traded,"
                 "Deliverable Quantity(gross across client level),% of Deliverable Quantity to Traded Quantity")
    lines += [f"20,{i},{s},EQ,{t},{dq},{p:.2f}" for i, (s, t, dq, p) in enumerate(rows, 1)]
    lines += ["20,90,AAA,BE,10,10,100.00", "20,91,DDD,EQ,abc,1,1.00"]     # another series; a broken row
    return "\n".join(lines) + "\n"


BULK = ("Date,Symbol,Security Name,Client Name,Buy/Sell,Quantity Traded,Trade Price / Wght. Avg. Price,Remarks\n"
        '14-DEC-2026,AAA,Aaa Limited,SOME FUND,BUY,"1,000",250.50,-\n'
        "14-DEC-2026,ZZZ,Zzz Limited,SOMEONE,SELL,5,1.00,-\n")
NO_DEALS = ("Date,Symbol,Security Name,Client Name,Buy/Sell,Quantity Traded,Trade Price / Wght. Avg. Price\n"
            "NO RECORDS,,,,,,\n")


def fake_fetch(files):
    calls = []

    def fetch(url):
        calls.append(url)
        got = files.get(url)
        if isinstance(got, Exception):
            raise got
        return got
    fetch.calls = calls
    return fetch


def evening_files(d: date = date(2026, 12, 14)):
    return {mto_url(d): (mto_text(d), POSTED), BULK_URL: (BULK, POSTED), BLOCK_URL: (NO_DEALS, POSTED)}


def quiet(_):
    pass


def _delivery_data(conn, days, symbols, pct=50.0):
    """The app's delivery_data table, which --seed reads."""
    conn.execute("CREATE TABLE IF NOT EXISTS delivery_data (symbol TEXT, date TEXT, traded_qty INTEGER, "
                 "delivery_qty INTEGER, delivery_pct REAL, UNIQUE(symbol, date))")
    conn.executemany("INSERT INTO delivery_data VALUES (?, ?, ?, ?, ?)",
                     [(s, d.isoformat(), 1000, int(10 * pct), pct) for d in days for s in symbols])
    conn.commit()


# ── Parsing ──────────────────────────────────────────────────────────────────

def test_parse_mto_keeps_eq_rows_and_reads_the_trade_date():
    day, rows = N.parse_mto(mto_text(date(2026, 12, 14)))
    assert day == "2026-12-14"
    assert [(r["symbol"], r["delivery_pct"]) for r in rows] == [("AAA", 60.0), ("BBB", 25.0), ("ZZZ", 50.0)]
    assert (rows[0]["traded_qty"], rows[0]["delivery_qty"]) == (1000, 600)
    day, _ = N.parse_mto(mto_text(date(2026, 12, 11), trade_date_line=False))    # the record-10 line
    assert day == "2026-12-11"


def test_parse_deals_reads_the_file_and_no_records():
    deals = N.parse_deals(BULK)
    assert len(deals) == 2
    assert deals[0] == {"trade_date": "2026-12-14", "symbol": "AAA", "client_name": "SOME FUND", "side": "BUY",
                        "quantity": 1000, "price": 250.5}
    assert N.parse_deals(NO_DEALS) == [] and N.parse_deals("NO RECORDS\n") == []
    with pytest.raises(ValueError):
        N.parse_deals("Day,Ticker,Qty\n14-DEC-2026,AAA,5\n")


def test_which_session_the_files_are_for():
    def at(*a):
        return datetime(*a, tzinfo=IST)
    assert N.files_session(at(2026, 12, 14, 20, 0), HOL) == date(2026, 12, 14)
    assert N.files_session(at(2026, 12, 14, 19, 0), HOL) == date(2026, 12, 11)    # too early: Friday's
    assert N.files_session(at(2026, 12, 15, 1, 0), HOL) == date(2026, 12, 14)
    assert N.files_session(at(2026, 12, 19, 10, 0), HOL) == date(2026, 12, 18)    # a Saturday
    assert N.files_session(at(2026, 12, 25, 21, 0), HOL) == date(2026, 12, 24)    # a holiday
    assert N.session_posted(at(2026, 12, 14, 18, 7), HOL) == date(2026, 12, 14)
    assert N.session_posted(at(2026, 12, 14, 12, 0), HOL) == date(2026, 12, 11)
    assert sessions.last_sessions(date(2026, 12, 28), 3, HOL) == [date(2026, 12, 23), date(2026, 12, 24),
                                                                 date(2026, 12, 28)]


class _Resp:
    def __init__(self, status, text="", headers=None):
        self.status_code, self.text, self.headers = status, text, headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _Session:
    def __init__(self, *resps):
        self.resps, self.urls = list(resps), []

    def get(self, url, timeout=None):
        self.urls.append(url)
        return self.resps.pop(0)


def test_fetcher_pauses_between_requests_and_reads_the_posting_time():
    pauses = []
    s = _Session(_Resp(200, "x", {"Last-Modified": "Mon, 14 Dec 2026 12:37:04 GMT"}), _Resp(404), _Resp(403))
    fetch = N.Fetcher(session=s, pause=pauses.append)
    assert fetch("u1") == ("x", datetime(2026, 12, 14, 18, 7, 4, tzinfo=IST))
    assert fetch("u2") is None
    with pytest.raises(N.NSERefused):
        fetch("u3")
    assert pauses == [N.PAUSE_SECONDS, N.PAUSE_SECONDS] and s.urls == ["u1", "u2", "u3"]


# ── The evening job ──────────────────────────────────────────────────────────

def test_dry_run_fetches_and_writes_nothing():
    conn = store.local()
    fetch = fake_fetch(evening_files())
    res = N.run(conn=conn, now=EVENING, hol=HOL, symbols=WATCH, fetch=fetch, out=quiet)
    assert fetch.calls == [mto_url(date(2026, 12, 14)), BULK_URL, BLOCK_URL]
    assert res["dry_run"] and res["delivery"] == {"2026-12-14": 2}
    assert all(store.count(conn, t) == 0 for t in (store.DELIVERY, store.DEALS, store.NSE_FILES))


def test_live_run_keeps_our_stocks_and_records_each_file():
    conn = store.local()
    N.run(live=True, conn=conn, now=EVENING, hol=HOL, symbols=WATCH, fetch=fake_fetch(evening_files()), out=quiet)
    rows = store.query(conn, f"SELECT symbol, delivery_pct, source FROM {store.DELIVERY} ORDER BY symbol")
    assert [(r["symbol"], r["delivery_pct"], r["source"]) for r in rows] == [("AAA", 60.0, "nse_mto"),
                                                                             ("BBB", 25.0, "nse_mto")]
    deals = store.query(conn, f"SELECT * FROM {store.DEALS}")
    assert [(d["symbol"], d["deal_type"], d["side"], d["quantity"]) for d in deals] == [("AAA", "bulk", "BUY", 1000)]
    files = {(r["kind"], r["session_date"]): (r["rows_in_file"], r["rows_kept"], r["note"])
             for r in store.query(conn, f"SELECT * FROM {store.NSE_FILES}")}
    assert files == {("delivery", "2026-12-14"): (3, 2, None), ("bulk", "2026-12-14"): (2, 1, None),
                     ("block", "2026-12-14"): (0, 0, "no deals")}
    again = fake_fetch(evening_files())                 # a second run that evening has nothing to fetch
    N.run(live=True, conn=conn, now=EVENING, hol=HOL, symbols=WATCH, fetch=again, out=quiet)
    assert again.calls == []


def test_a_later_run_catches_up_missed_delivery_files():
    conn = store.local()
    d10, d11 = date(2026, 12, 10), date(2026, 12, 11)
    posted10 = datetime(2026, 12, 10, 18, 7, tzinfo=IST)
    first = {mto_url(d10): (mto_text(d10), posted10), BULK_URL: (NO_DEALS, posted10), BLOCK_URL: (NO_DEALS, posted10)}
    N.run(live=True, conn=conn, now=datetime(2026, 12, 10, 20, 0, tzinfo=IST), hol=HOL, symbols=WATCH,
          fetch=fake_fetch(first), out=quiet)
    later = fake_fetch({**evening_files(), mto_url(d11): (mto_text(d11), None)})    # 11 Dec's evening was missed
    N.run(live=True, conn=conn, now=EVENING, hol=HOL, symbols=WATCH, fetch=later, out=quiet)
    assert later.calls == [mto_url(d11), mto_url(date(2026, 12, 14)), BULK_URL, BLOCK_URL]
    assert N.stored_sessions(conn, "delivery") == ["2026-12-10", "2026-12-11", "2026-12-14"]
    assert N.stored_sessions(conn, "block") == ["2026-12-10", "2026-12-14"]


def test_missing_or_misdated_files_are_not_recorded_and_are_tried_again():
    conn = store.local()
    d = date(2026, 12, 14)
    N.run(live=True, conn=conn, now=EVENING, hol=HOL, symbols=WATCH,
          fetch=fake_fetch({**evening_files(), mto_url(d): None}), out=quiet)
    assert N.stored_sessions(conn, "delivery") == [] and N.stored_sessions(conn, "bulk") == ["2026-12-14"]
    misdated = fake_fetch({mto_url(d): (mto_text(date(2026, 12, 11)), POSTED)})
    res = N.run(live=True, conn=conn, now=EVENING, hol=HOL, symbols=WATCH, fetch=misdated, out=quiet)
    assert misdated.calls == [mto_url(d)]               # the deal files are already stored
    assert res["delivery"] == {"2026-12-14": "dated 2026-12-11"} and N.stored_sessions(conn, "delivery") == []


def test_counts_only_output_never_names_a_stock():
    stocks = {"AAA", "BBB", "CCC"}                      # CCC isn't in the file; AAA has a deal
    shown = {}
    for names in (True, False):
        lines = []
        N.run(live=True, conn=store.local(), now=EVENING, hol=HOL, symbols=stocks, names=names,
              fetch=fake_fetch(evening_files()), out=lines.append)
        shown[names] = "\n".join(lines)
    assert "no EQ row for CCC" in shown[True] and "AAA: BUY 1,000" in shown[True]
    assert not any(s in shown[False] for s in stocks)
    assert "1 of our stocks have no EQ row" in shown[False] and "1 for our stocks" in shown[False]


def test_a_refusal_stops_the_run_and_keeps_what_was_fetched():
    conn = store.local()
    fetch = fake_fetch({**evening_files(), BULK_URL: N.NSERefused("HTTP 403")})
    res = N.run(live=True, conn=conn, now=EVENING, hol=HOL, symbols=WATCH, fetch=fetch, out=quiet)
    assert res["stopped"] and fetch.calls == [mto_url(date(2026, 12, 14)), BULK_URL]
    assert store.count(conn, store.DELIVERY) == 2 and N.stored_sessions(conn, "bulk") == []


# ── History and flags ────────────────────────────────────────────────────────

def test_seed_copies_the_last_20_sessions_once_and_the_job_carries_on_from_there():
    conn = store.local()
    days = sessions.last_sessions(date(2026, 12, 11), 25, HOL)
    _delivery_data(conn, days, ["AAA", "BBB", "ZZZ"])
    res = N.seed(conn=conn, symbols=WATCH, hol=HOL, now=EVENING, out=quiet)
    assert (res["sessions"], res["rows"], res["gaps"]) == (20, 40, [])
    assert store.count(conn, store.DELIVERY) == 0                    # a dry run
    for _ in range(2):                                               # the second copy adds nothing
        N.seed(live=True, conn=conn, symbols=WATCH, hol=HOL, now=EVENING, out=quiet)
    assert store.count(conn, store.DELIVERY) == 40
    assert N.stored_sessions(conn, "delivery") == [d.isoformat() for d in days[-20:]]
    fetch = fake_fetch(evening_files())
    N.run(live=True, conn=conn, now=EVENING, hol=HOL, symbols=WATCH, fetch=fetch, out=quiet)
    assert fetch.calls == [mto_url(date(2026, 12, 14)), BULK_URL, BLOCK_URL]


def test_flags_need_20_earlier_sessions_and_list_the_deals():
    conn = store.local()
    stocks = {"AAA", "BBB", "CCC"}
    days = sessions.last_sessions(date(2026, 12, 11), 20, HOL)
    _delivery_data(conn, days, sorted(stocks), pct=50.0)
    N.seed(live=True, conn=conn, symbols=stocks, hol=HOL, now=EVENING, out=quiet)
    conn.execute(f"DELETE FROM {store.DELIVERY} WHERE symbol = 'BBB' AND trade_date = ?", (days[0].isoformat(),))
    # 14 Dec: AAA at 1.32 times its median, CCC at 1.28 times, BBB with only 19 earlier sessions.
    d = date(2026, 12, 14)
    rows = (("AAA", 1000, 660, 66.0), ("BBB", 1000, 640, 64.0), ("CCC", 1000, 640, 64.0))
    N.run(live=True, conn=conn, now=EVENING, hol=HOL, symbols=stocks, out=quiet,
          fetch=fake_fetch({**evening_files(), mto_url(d): (mto_text(d, rows=rows), POSTED)}))
    res = N.flags(conn, d, stocks)
    a, b, c = (res["stocks"][s] for s in ("AAA", "BBB", "CCC"))
    assert (a["median_20"], a["ratio"], a["delivery_spike"]) == (50.0, 1.32, True)
    assert (c["ratio"], c["delivery_spike"]) == (1.28, False)
    assert (b["delivery_pct"], b["delivery_spike"]) == (64.0, None)
    assert a["deals"] == [{"deal_type": "bulk", "side": "BUY", "quantity": 1000, "price": 250.5,
                           "client_name": "SOME FUND"}]
    assert set(res["files"]) == {"delivery", "bulk", "block"}
    assert N.flags(conn, date(2026, 12, 15), stocks)["files"] == {}          # not fetched yet
    lines = []
    N.print_flags(res, out=lines.append)
    assert "    AAA: 66.0% against 50.0% (1.32x)" in lines
    assert any("not checked: BBB" in line for line in lines)
