"""Offline tests for M2 (results calendar) and the trading-day helper.
No network: NSE responses are fixtures, the store is SQLite in memory."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime

import pytest

from move_signal import results_calendar as RC, sessions, store

IST = RC.IST
HOL = sessions.Holidays(frozenset({"2027-01-26"}), frozenset({2027}))    # Republic Day, a Tuesday
SCOPE = {"INFY": ("holding", "nifty500"), "TCS": ("nifty500",), "ABC": ("watchlist",)}


def ev(symbol, day, purpose="Financial Results", desc="To consider and approve the financial results", company=None):
    return {"symbol": symbol, "company": company or f"{symbol} Limited", "purpose": purpose, "bm_desc": desc, "date": day}


RAW = [
    ev("INFY", "15-Jan-2027"),
    ev("INFY", "15-Jan-2027", purpose="Financial Results/Dividend"),     # same meeting listed twice
    ev("TCS", "12-Jan-2027", purpose="Other business matters", desc="Financial Results for the quarter"),
    ev("ABC", "20-Jan-2027", purpose="Fund Raising", desc="To consider raising funds"),   # not results
    ev("XYZ", "13-Jan-2027"),                                             # results, outside scope
    ev("BAD", "not a date"),
]


def quiet(*_):
    pass


# ── Parsing ──────────────────────────────────────────────────────────────────

def test_parse_day():
    assert RC.parse_day("01-Oct-2026") == "2026-10-01"
    assert RC.parse_day("2026-10-01") == "2026-10-01"
    assert RC.parse_day("soon") is None


def test_results_meetings_filters_dedupes_and_tags_scope():
    got = RC.results_meetings(RAW, SCOPE)
    assert [(m["symbol"], m["event_date"]) for m in got] == [
        ("TCS", "2027-01-12"), ("XYZ", "2027-01-13"), ("INFY", "2027-01-15")]
    infy = got[-1]
    assert infy["purpose"] == "Financial Results/Dividend" and infy["scope"] == ["holding", "nifty500"]
    assert got[1]["scope"] == []                                          # kept, but outside scope


# ── Saving: first sighting is kept ───────────────────────────────────────────

def test_dry_run_writes_nothing_and_live_keeps_the_first_sighting():
    conn = sqlite3.connect(":memory:")
    t1 = datetime(2027, 1, 2, 7, 0, tzinfo=IST)
    dry = RC.run(date(2027, 1, 2), date(2027, 3, 3), conn=conn, raw=RAW, scope_map=SCOPE, now=t1, out=quiet)
    assert dry["dry_run"] and dry["results_meetings"] == 3 and dry["new"] == 3
    assert conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == 0

    RC.run(date(2027, 1, 2), date(2027, 3, 3), live=True, conn=conn, raw=RAW, scope_map=SCOPE, now=t1, out=quiet)
    t2 = datetime(2027, 1, 3, 7, 0, tzinfo=IST)
    moved = RAW[:3] + [ev("TCS", "12-Jan-2027", purpose="Financial Results/Dividend")]
    again = RC.run(date(2027, 1, 3), date(2027, 3, 4), live=True, conn=conn, raw=moved, scope_map=SCOPE,
                   now=t2, out=quiet)
    assert again["new"] == 0
    tcs = store.query(conn, f"SELECT * FROM {store.CALENDAR} WHERE symbol = 'TCS'")[0]
    assert tcs["purpose"] == "Financial Results/Dividend"
    assert tcs["fetched_at"] == t1.isoformat(timespec="seconds")        # first sighting kept
    assert tcs["last_seen_at"] == t2.isoformat(timespec="seconds")
    xyz = store.query(conn, f"SELECT last_seen_at FROM {store.CALENDAR} WHERE symbol = 'XYZ'")[0]
    assert xyz["last_seen_at"] == t1.isoformat(timespec="seconds")       # not listed the second time
    log = store.query(conn, f"SELECT source, rows_seen, rows_kept FROM {store.FETCHES} ORDER BY fetched_at")
    assert log == [{"source": "event_calendar", "rows_seen": 6, "rows_kept": 3},
                   {"source": "event_calendar", "rows_seen": 4, "rows_kept": 2}]     # XYZ no longer listed


def test_a_fetch_with_nothing_to_save_still_counts_as_fresh():
    conn = sqlite3.connect(":memory:")
    t = datetime(2027, 3, 1, 7, 0, tzinfo=IST)
    RC.run(date(2027, 3, 1), date(2027, 4, 30), live=True, conn=conn, raw=[], scope_map={}, now=t, out=quiet)
    res = RC.soon(conn, date(2027, 3, 1), hol=HOL, now=datetime(2027, 3, 1, 9, 0, tzinfo=IST))
    assert res["available"] and not res["stale"] and res["meetings"] == []
    assert res["last_fetch"] == t.isoformat(timespec="seconds")


def test_a_saved_response_is_not_a_fresh_fetch():
    conn = sqlite3.connect(":memory:")
    t = datetime(2027, 1, 22, 7, 0, tzinfo=IST)
    RC.run(date(2027, 1, 1), date(2027, 3, 1), live=True, conn=conn, raw=RAW, scope_map=SCOPE, now=t,
           source=RC.FILE_SOURCE, out=quiet)
    res = RC.soon(conn, date(2027, 1, 12), hol=HOL, now=t)
    assert not res["available"] and res["stale"] and res["last_fetch"] is None


# ── Soon ─────────────────────────────────────────────────────────────────────

def _calendar(rows, fetched="2027-01-22T07:00:00+05:30"):
    conn = store.local()
    store.insert_many(conn, store.CALENDAR, store.CALENDAR_COLS, rows)
    store.insert_many(conn, store.FETCHES, store.FETCH_COLS, [("event_calendar", fetched, None, None, 0, 0)])
    return conn


def test_soon_counts_trading_days_includes_weekend_meetings_and_drops_stale_ones():
    fresh, old = "2027-01-22T07:00:00+05:30", "2027-01-18T07:00:00+05:30"
    rows = [
        ("INFY", "2027-01-23", "Financial Results", None, None, '["holding","nifty500"]', fresh, fresh),   # Saturday
        ("TCS", "2027-01-26", "Financial Results", None, None, '["nifty500"]', fresh, fresh),             # holiday
        ("ABC", "2027-01-27", "Financial Results", None, None, '["watchlist"]', fresh, fresh),            # 3rd session
        ("LATE", "2027-01-28", "Financial Results", None, None, '["nifty500"]', fresh, fresh),            # 4th session
        ("MOVED", "2027-01-25", "Financial Results", None, None, '["nifty500"]', old, old),               # stale
        ("OUT", "2027-01-25", "Financial Results", None, None, "[]", fresh, fresh),                       # out of scope
    ]
    now = datetime(2027, 1, 22, 9, 0, tzinfo=IST)
    res = RC.soon(_calendar(rows), date(2027, 1, 22), hol=HOL, now=now)       # a Friday
    assert res["sessions"] == ["2027-01-22", "2027-01-25", "2027-01-27"]     # 26th is a holiday
    assert [m["symbol"] for m in res["meetings"]] == ["INFY", "TCS", "ABC"]
    assert res["meetings"][0]["scope"] == ["holding", "nifty500"]
    assert res["available"] and not res["stale"] and res["holidays_unknown_for"] == []


def test_soon_without_a_calendar_or_fresh_fetch():
    res = RC.soon(sqlite3.connect(":memory:"), date(2027, 1, 22), hol=HOL, now=datetime(2027, 1, 22, tzinfo=IST))
    assert not res["available"] and res["meetings"] == []
    old = "2027-01-10T07:00:00+05:30"
    conn = _calendar([("INFY", "2027-01-22", "Financial Results", None, None, '["holding"]', old, old)], fetched=old)
    res = RC.soon(conn, date(2027, 1, 22), hol=HOL, now=datetime(2027, 1, 22, 9, tzinfo=IST))
    assert res["stale"] and res["meetings"] == []
    unknown = RC.soon(conn, date(2028, 1, 3), hol=HOL, now=datetime(2028, 1, 3, tzinfo=IST))
    assert unknown["holidays_unknown_for"] == [2028]


# ── Pass test ────────────────────────────────────────────────────────────────

EARNINGS_SQL = """CREATE TABLE earnings_events (id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL,
    broadcast_ts TEXT NOT NULL, period_start TEXT, period_end TEXT, relating_to TEXT, audited TEXT,
    consolidated TEXT, financial_year TEXT, seq_number TEXT,
    UNIQUE(symbol, period_end, consolidated, broadcast_ts))"""


def _season():
    conn = store.local()
    conn.execute(EARNINGS_SQL)
    results = [("AAA", "2026-10-15T17:30:00", "Standalone"), ("AAA", "2026-10-15T17:45:00", "Consolidated"),
               ("BBB", "2026-10-21T00:40:00", "Standalone"),     # just after midnight: meeting was the 20th
               ("CCC", "2026-10-25T16:00:00", "Standalone"),     # no meeting in the calendar
               ("DDD", "2026-11-05T15:00:00", "Standalone"),     # meeting first seen the day before
               ("ZZZ", "2026-10-16T15:00:00", "Standalone")]     # not in the universe
    conn.executemany("INSERT INTO earnings_events (symbol, broadcast_ts, period_end, consolidated) VALUES (?, ?, '2026-09-30', ?)",
                     results)
    cal = [("AAA", "2026-10-15", "2026-10-10T07:00:00+05:30"), ("BBB", "2026-10-20", "2026-10-18T07:00:00+05:30"),
           ("DDD", "2026-11-05", "2026-11-04T07:00:00+05:30")]
    store.insert_many(conn, store.CALENDAR, store.CALENDAR_COLS,
                      [(s, d, "Financial Results", None, None, "[]", f, f) for s, d, f in cal])
    return conn


def test_check_coverage_and_notice():
    conn, uni = _season(), {"AAA", "BBB", "CCC", "DDD"}
    cov = RC.check(conn, date(2026, 10, 1), date(2026, 11, 30), universe=uni, out=quiet)
    assert (cov["results"], cov["hits"], cov["passed"]) == (4, 3, False)        # CCC missing
    assert cov["misses"] == ["CCC 2026-10-25T16:00:00 (not in calendar)"]
    note = RC.check(conn, date(2026, 10, 1), date(2026, 11, 30), notice=True, universe=uni, out=quiet)
    assert (note["results"], note["hits"]) == (4, 2)                              # DDD seen 1 day ahead
    only = RC.check(conn, date(2026, 10, 1), date(2026, 11, 30), universe={"AAA"}, period_end="2026-09-30", out=quiet)
    assert only["passed"] and only["share"] == 1.0


def test_refresh_results_dry_run_fetches_but_writes_nothing(monkeypatch):
    from quant_engine.data import backfill_earnings as be
    conn = store.local()
    conn.execute(EARNINGS_SQL)
    conn.execute("INSERT INTO earnings_events (symbol, broadcast_ts) VALUES ('OLD', '2026-06-07T23:06:17')")
    row = {"symbol": "NEW", "broadcast_ts": "2026-07-10T18:00:00", "period_start": None, "period_end": "2026-06-30",
           "relating_to": "Q1", "audited": "Un-Audited", "consolidated": "Standalone", "financial_year": "",
           "seq_number": "1"}
    asked = []
    monkeypatch.setattr(be, "_session", lambda: None)
    monkeypatch.setattr(be, "_fetch_month_integrated", lambda s, f, t: asked.append(("i", f)) or [row])
    monkeypatch.setattr(be, "_fetch_month", lambda s, f, t: asked.append(("l", f)) or [])
    dry = RC.refresh_results(conn=conn, until=date(2026, 7, 31), pause=0, out=quiet)
    # from a week before the last stored broadcast: 31 May, then June, then July
    assert {f for _, f in asked} == {date(2026, 5, 31), date(2026, 6, 1), date(2026, 7, 1)}
    assert dry["fetched"] == 3 and store.count(conn, "earnings_events") == 1     # nothing written
    live = RC.refresh_results(conn=conn, live=True, until=date(2026, 7, 31), pause=0, out=quiet)
    assert live["added"] == 1                                                     # the same row 3 times: one insert


def test_refresh_results_live_can_reuse_what_the_dry_run_saved(monkeypatch, tmp_path):
    from quant_engine.data import backfill_earnings as be
    conn = store.local()
    conn.execute(EARNINGS_SQL)
    conn.execute("INSERT INTO earnings_events (symbol, broadcast_ts) VALUES ('OLD', '2026-06-07T23:06:17')")
    row = {c: None for c in be.INSERT_COLS} | {"symbol": "NEW", "broadcast_ts": "2026-07-10T18:00:00",
                                               "period_end": "2026-06-30", "consolidated": "Standalone"}
    monkeypatch.setattr(be, "_session", lambda: None)
    monkeypatch.setattr(be, "_fetch_month_integrated", lambda s, f, t: [row])
    monkeypatch.setattr(be, "_fetch_month", lambda s, f, t: [])
    saved = tmp_path / "fetched.json"
    RC.refresh_results(conn=conn, until=date(2026, 7, 31), pause=0, save_to=saved, out=quiet)

    def no_nse(*_):
        raise AssertionError("the live run must reuse the saved rows")

    monkeypatch.setattr(be, "_session", no_nse)
    live = RC.refresh_results(conn=conn, live=True, rows=json.loads(saved.read_text()), out=quiet)
    assert live["added"] == 1 and store.count(conn, "earnings_events") == 2


# ── Trading days ─────────────────────────────────────────────────────────────

def test_next_sessions_skip_weekends_and_holidays():
    assert sessions.next_sessions(date(2027, 1, 23), 3, HOL) == [date(2027, 1, 25), date(2027, 1, 27), date(2027, 1, 28)]
    assert HOL.covers(date(2027, 5, 1)) and not HOL.covers(date(2028, 1, 3))


def test_merge_adds_new_years_and_keeps_old_ones():
    current = {"years": [2026], "holidays": [{"date": "2026-12-25", "name": "Christmas"}]}
    nse = {"CM": [{"tradingDate": "26-Jan-2027", "description": "Republic Day"}]}
    merged = sessions.merge(current, nse, date(2026, 12, 20))
    assert merged["years"] == [2026, 2027]
    assert [h["date"] for h in merged["holidays"]] == ["2026-12-25", "2027-01-26"]


def test_the_holiday_file_is_nses_2026_list():
    hol = sessions.load()
    assert 2026 in hol.years and "2026-12-25" in hol.dates and "2026-01-26" in hol.dates
    for d in hol.dates:
        date.fromisoformat(d)
    data = json.loads(sessions.HOLIDAYS_PATH.read_text())
    assert data["years"] == sorted({int(h["date"][:4]) for h in data["holidays"]})
