"""Offline tests for M1. No network, no real database files: a fake CATALAN
store in memory, a fake model, and a fake HTTP layer for the transport."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime

import pytest

from move_signal import config, materiality as M, prompt as P, store, transport
from move_signal.transport import ModelDrift, QuotaExhausted, Reply, Transient

IST = M.IST
NOW = datetime(2026, 12, 13, 9, 0, tzinfo=IST)
SINCE, UNTIL = date(2026, 12, 10), date(2026, 12, 12)
RESULTS_TEXT = "Revenue grew 12% year on year to Rs 41,000 crore. The Board declared an interim dividend."

# id, symbol, seq_id, company, announced_at, headline, category, attachment_size
ANNOUNCEMENTS = [
    (1, "INFY", "s1", "Infosys Limited", "2026-12-10T18:05:00",
     "Infosys Limited has informed the Exchange about Financial Results", "Outcome of Board Meeting", "200 KB"),
    (2, "INFY", "s2", "Infosys Limited", "2026-12-10T09:00:00",
     "Infosys Limited has informed the Exchange about Trading Window closure", "Trading Window", "50 KB"),
    (3, "TATASTEEL", "s3", "Tata Steel Limited", "2026-12-11T10:00:00",
     "Tata Steel Limited has informed the Exchange about Schedule of meet", "Analysts/Institutional Investor Meet/Con. Call Updates", "80 KB"),
    (4, "RELIANCE", "s4", "Reliance Industries", "2026-12-11T11:00:00",
     "Reliance Industries has informed the Exchange about an order", "Bagging/Receiving of orders/contracts", "90 KB"),
    (5, "APLLTD", "s5", "Alembic Pharmaceuticals", "2026-12-11T12:00:00",
     "Alembic Pharmaceuticals has informed the Exchange about USFDA approval", "Press Release", "120 KB"),
    (6, "TATASTEEL", "s6", "Tata Steel Limited", "2026-12-12T08:00:00",
     "Tata Steel Limited has informed the Exchange about Credit Rating", "Credit Rating", "70 KB"),
    (7, "INFY", "s7", "Infosys Limited", "2026-12-09T10:00:00",
     "Infosys Limited has informed the Exchange about an acquisition", "Acquisition", "60 KB"),
    (8, "TATASTEEL", "s8", "Tata Steel Limited", "2026-12-12T08:00:05",
     "Tata Steel Limited has informed the Exchange about Credit Rating", "Credit Rating", "70 KB"),
]
PDFS = [(1, "ok", RESULTS_TEXT), (6, "unreadable", None)]
SCOPE = {"INFY": ("holding", "nifty500"), "TATASTEEL": ("holding", "nifty500"), "APLLTD": ("holding",)}
GOOD = {"evidence_quote": "Revenue grew 12% year on year", "reason": "Results show strong growth.",
        "materiality": "high", "direction": "up"}


@pytest.fixture
def cat_conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE announcements (id INTEGER PRIMARY KEY, symbol TEXT, seq_id TEXT, company TEXT,
            announced_at TEXT, headline TEXT, category TEXT, attachment_size TEXT,
            attachment_url TEXT DEFAULT 'https://nsearchives.nseindia.com/corporate/test.pdf');
        CREATE TABLE pdf_texts (announcement_id INTEGER PRIMARY KEY, status TEXT, text TEXT);
    """)
    conn.executemany("INSERT INTO announcements (id, symbol, seq_id, company, announced_at, headline, "
                     "category, attachment_size) VALUES (?,?,?,?,?,?,?,?)", ANNOUNCEMENTS)
    conn.executemany("INSERT INTO pdf_texts VALUES (?,?,?)", PDFS)
    return conn


@pytest.fixture
def ms_conn():
    return store.local()          # same tables as Turso, in memory


MAT, RUNS, PROMPTS = store.MATERIALITY, store.RUNS, store.PROMPTS


def fake_generate(answer=GOOD, fail_on=None, exc=None):
    calls = []

    def gen(prompt, schema):
        calls.append(prompt)
        if fail_on is not None and len(calls) == fail_on:
            raise exc
        return Reply(dict(answer), json.dumps(answer), 1000, 50)

    gen.calls = calls
    return gen


def quiet(*_):
    pass


# ── Selection ────────────────────────────────────────────────────────────────

def test_candidates_apply_scope_filters_skip_list_and_order(cat_conn):
    rows, counts = M.candidates(cat_conn, SINCE, UNTIL, SCOPE)
    assert counts["in_window"] == 7                 # id 7 is the day before
    assert counts["in_scope"] == 6                  # RELIANCE is not in scope
    assert counts["excluded_category"] == 1         # trading window, CATALAN's rule
    assert counts["excluded_duplicate"] == 1        # the credit rating posted twice
    assert counts["skipped_procedural"] == 1        # investor meet, M1's rule
    assert [r["symbol"] for r in rows] == ["TATASTEEL", "APLLTD", "INFY"]   # newest first
    kinds = {r["symbol"]: r["input_kind"] for r in rows}
    assert kinds == {"TATASTEEL": "headline", "APLLTD": "headline", "INFY": "pdf"}


def test_scope_tags_each_source():
    s = M.scope(hold=["INFY"], watch=["ABC"], universe=["INFY", "TCS"])
    assert s == {"INFY": ("holding", "nifty500"), "ABC": ("watchlist",), "TCS": ("nifty500",)}
    assert "TCS" not in M.scope(include_universe=False, hold=["INFY"], watch=[])


def test_holdings_and_watchlist_parsing(tmp_path):
    js = tmp_path / "portfolio.js"
    js.write_text("export const portfolio = [{ displaySymbol: 'INFY' }, { displaySymbol: \"TMPV\" }];")
    assert M.holdings(js) == ["INFY", "TMPV"]
    assert M.watchlist(tmp_path / "missing.json") == []
    wl = tmp_path / "watchlist.json"
    wl.write_text(json.dumps({"symbols": [" reliance ", "", "TCS"]}))
    assert M.watchlist(wl) == ["RELIANCE", "TCS"]


def test_real_portfolio_config_parses():
    assert len(M.holdings()) >= 1


# ── Answers ──────────────────────────────────────────────────────────────────

def test_check_answer_clean_and_failures():
    source = "headline\n" + RESULTS_TEXT
    fields, checks = M.check_answer(GOOD, source)
    assert checks == [] and fields["materiality"] == "high"

    _, checks = M.check_answer({**GOOD, "evidence_quote": "Profit doubled"}, source)
    assert checks == ["quote_not_in_text"]

    _, checks = M.check_answer({**GOOD, "evidence_quote": '"Revenue grew 12%\n year on year."'}, source)
    assert checks == []                              # quotes, case and spacing are forgiven

    fields, checks = M.check_answer({**GOOD, "materiality": "huge", "reason": "word " * 21}, source)
    assert fields["materiality"] is None
    assert set(checks) == {"bad_materiality", "reason_over_20_words"}

    assert M.check_answer(None, source)[1] == ["unparseable"]


def test_quote_check_on_cases_from_the_first_live_run():
    text = ("has upgraded the company’s esg score to 77.6 for fy 2025 -26 from76.6 infy 2024 -25. "
            "Mr. B. Thor (DIN: 11452424), Non- Executive Director of the Company, has tendered his "
            "resignation. The company is not aware of any information or announcement, including any "
            "impending announcement, which may have a bearing on the price/volume behaviour.")
    # spacing glitches from PDF extraction, curly vs straight apostrophes
    assert M.quote_check("upgraded the Company's ESG score to 77.6 for FY 2025 -26 from 76.6 in FY 2024 -25.", text) is None
    # '...' marking skipped words, as long as the parts appear in order
    assert M.quote_check("not aware of any information or announcement... which may have a bearing on the "
                         "price/volume behaviour", text) is None
    assert M.quote_check("which may have a bearing … not aware of any information", text) is not None
    # mostly copied, but a bracket dropped without marking it
    assert M.quote_check("Mr. B. Thor, Non-Executive Director of the Company, has tendered his resignation", text) == "quote_edited"
    # not in the text at all
    assert M.quote_check("Net profit rose 40% on strong export demand", text) == "quote_not_in_text"
    assert M.quote_check("  ", text) == "no_quote"


def test_recheck_rewrites_only_quote_flags(cat_conn, ms_conn):
    gen = fake_generate(answer={**GOOD, "evidence_quote": "Revenue grew 12% ... interim dividend"})
    M.run(SINCE, UNTIL, live=True, cat_conn=cat_conn, ms_conn=ms_conn, scope_map=SCOPE,
          generate=gen, now=NOW, out=quiet)
    ms_conn.execute(f"UPDATE {MAT} SET checks = ? WHERE symbol = 'INFY'",
                    (json.dumps(["quote_not_in_text", "reason_over_20_words"]),))   # as an older checker stored it
    result = M.recheck(ms_conn=ms_conn, cat_conn=cat_conn, out=quiet)
    infy = ms_conn.execute(f"SELECT checks FROM {MAT} WHERE symbol = 'INFY'").fetchone()
    assert json.loads(infy["checks"]) == ["reason_over_20_words"]
    tata = ms_conn.execute(f"SELECT checks FROM {MAT} WHERE symbol = 'TATASTEEL'").fetchone()
    assert json.loads(tata["checks"]) == ["quote_not_in_text"]       # headline-only: still not found
    assert result["after"]["quote_not_in_text"] == result["before"]["quote_not_in_text"] - 1


def test_prompt_hash_tracks_every_input_and_render_is_brace_safe():
    assert P.PROMPT_HASH == P.compute_hash()
    assert P.compute_hash(template=P.TEMPLATE + " ") != P.PROMPT_HASH
    assert P.compute_hash(max_doc_chars=1) != P.PROMPT_HASH
    text = P.render("Co {x}", "Cat", "Head {0}", "Doc {y}")
    assert "Co {x}" in text and "Head {0}" in text and "<<" not in text


def test_long_documents_are_capped(cat_conn):
    row = {"symbol": "X", "company": "X", "category": "c", "headline": "h",
           "input_kind": "pdf", "pdf_text": "a" * (config.MAX_DOC_CHARS + 500)}
    text, source = M.build_prompt(row)
    assert source.count("a") == config.MAX_DOC_CHARS


# ── Runs ─────────────────────────────────────────────────────────────────────

def test_dry_run_calls_nothing_and_writes_nothing(cat_conn, monkeypatch):
    empty = sqlite3.connect(":memory:")                  # stands in for a Turso with no tables yet
    monkeypatch.setattr(store, "turso", lambda: empty)

    def boom(*_):
        raise AssertionError("a dry run must not call the model")

    out = M.run(SINCE, UNTIL, cat_conn=cat_conn, scope_map=SCOPE, generate=boom, now=NOW, out=quiet)
    assert out["dry_run"] and out["batch"] == 3 and out["estimated_cost_usd"] > 0
    assert empty.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == 0   # no table made


def test_connect_makes_tables_only_when_asked():
    empty = sqlite3.connect(":memory:")
    assert store.connect(create=False, conn=empty) is None
    made = store.connect(create=True, conn=empty)
    for table in (MAT, RUNS, PROMPTS, store.CALENDAR):
        assert store.has_table(made, table)
    assert store.connect(create=False, conn=empty) is empty


def test_live_run_stores_results_and_never_scores_a_pair_twice(cat_conn, ms_conn):
    gen = fake_generate()
    first = M.run(SINCE, UNTIL, live=True, cat_conn=cat_conn, ms_conn=ms_conn, scope_map=SCOPE,
                  generate=gen, now=NOW, out=quiet)
    assert first["stored"] == 3 and len(gen.calls) == 3
    row = ms_conn.execute(f"SELECT * FROM {MAT} WHERE symbol='INFY'").fetchone()
    assert (row["materiality"], row["direction"], row["input_kind"]) == ("high", "up", "pdf")
    assert json.loads(row["checks"]) == [] and row["cost_usd"] == pytest.approx(M.cost_usd(1000, 50))
    tata = ms_conn.execute(f"SELECT checks FROM {MAT} WHERE symbol='TATASTEEL'").fetchone()
    assert json.loads(tata["checks"]) == ["quote_not_in_text"]   # headline-only input has no such text

    again = M.run(SINCE, UNTIL, live=True, cat_conn=cat_conn, ms_conn=ms_conn, scope_map=SCOPE,
                  generate=gen, now=NOW, out=quiet)
    assert again["called"] == 0 and len(gen.calls) == 3


def test_live_run_saves_filing_details_and_labels_the_prompt(cat_conn, ms_conn):
    M.run(SINCE, UNTIL, live=True, cat_conn=cat_conn, ms_conn=ms_conn, scope_map=SCOPE,
          generate=fake_generate(), now=NOW, out=quiet)
    row = ms_conn.execute(f"SELECT company, headline, attachment_url FROM {MAT} WHERE symbol='INFY'").fetchone()
    assert row["company"] == "Infosys Limited" and "Financial Results" in row["headline"]
    assert row["attachment_url"].startswith("https://nsearchives.nseindia.com/")
    labels = dict(ms_conn.execute(f"SELECT prompt_hash, version FROM {PROMPTS}").fetchall())
    assert labels[P.PROMPT_HASH] == P.VERSION and labels["47d16bc152087cd5"] == "v1"


def _old_local_file(path):
    """The pre-Turso file: unprefixed tables, and the first release's columns."""
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE materiality (symbol TEXT NOT NULL, seq_id TEXT NOT NULL, prompt_hash TEXT NOT NULL,
            model_id TEXT NOT NULL, announced_at TEXT NOT NULL, category TEXT, scope TEXT NOT NULL,
            input_kind TEXT NOT NULL, materiality TEXT, direction TEXT, reason TEXT, evidence_quote TEXT,
            checks TEXT NOT NULL, input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL,
            run_id TEXT NOT NULL, scored_at_ist TEXT NOT NULL, PRIMARY KEY (symbol, seq_id, prompt_hash, model_id));
        CREATE TABLE runs (run_id TEXT PRIMARY KEY, started_at_ist TEXT NOT NULL, finished_at_ist TEXT,
            model_id TEXT NOT NULL, prompt_hash TEXT NOT NULL, selected INTEGER NOT NULL, called INTEGER NOT NULL,
            stored INTEGER NOT NULL, failed INTEGER NOT NULL, input_tokens INTEGER NOT NULL,
            output_tokens INTEGER NOT NULL, cost_usd REAL NOT NULL, stop_reason TEXT);
        INSERT INTO materiality (symbol, seq_id, prompt_hash, model_id, announced_at, scope, input_kind,
            materiality, checks, cost_usd, run_id, scored_at_ist)
            VALUES ('INFY', 's1', 'h', 'm', '2026-12-10T18:05:00', '["holding"]', 'pdf', 'high', '[]',
                    0.0007, 'r1', '2026-12-14T01:35:00'),
                   ('TCS', 's2', 'h', 'm', '2026-12-11T09:00:00', '["nifty500"]', 'headline', 'low', '[]',
                    0.0005, 'r1', '2026-12-14T01:36:00');
        INSERT INTO runs VALUES ('r1', '2026-12-14T01:35:28+05:30', '2026-12-14T02:00:49+05:30', 'm', 'h',
                                 401, 200, 200, 0, 318755, 15271, 0.1338, NULL);
    """)
    conn.commit()
    conn.close()


def test_migrate_copies_an_older_local_file_once(tmp_path):
    old = tmp_path / "old.db"
    _old_local_file(old)
    target = sqlite3.connect(":memory:")
    dry = store.migrate_local_file(old, target, out=quiet)
    assert dry[MAT]["local"] == 2 and target.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == 0
    live = store.migrate_local_file(old, target, live=True, out=quiet)
    assert live[MAT] == {"local": 2, "before": 0, "after": 2, "absent": 0}
    assert live[RUNS]["after"] == 1 and PROMPTS not in live          # the old file had no prompts table
    row = store.query(target, f"SELECT * FROM {MAT} WHERE symbol = 'INFY'")[0]
    assert (row["materiality"], row["cost_usd"], row["headline"]) == ("high", 0.0007, None)
    again = store.migrate_local_file(old, target, live=True, out=quiet)
    assert again[MAT]["after"] == 2 and again[RUNS]["after"] == 1    # a second copy adds nothing


def test_insert_many_chunks_and_upserts():
    conn = store.local()
    rows = [(f"S{i}", "2027-01-1" + str(i % 9), "Financial Results", None, None, "[]", "t0", "t0") for i in range(25)]
    assert store.insert_many(conn, store.CALENDAR, store.CALENDAR_COLS, rows, chunk=10) == 25
    assert store.count(conn, store.CALENDAR) == 25
    seen_again = [(s, d, "Financial Results/Dividend", None, None, "[]", "t1", "t1") for s, d, *_ in rows[:3]]
    store.insert_many(conn, store.CALENDAR, store.CALENDAR_COLS, seen_again,
                      on_conflict="ON CONFLICT (symbol, event_date) DO UPDATE SET "
                                  "purpose = excluded.purpose, last_seen_at = excluded.last_seen_at")
    r = store.query(conn, f"SELECT * FROM {store.CALENDAR} WHERE symbol = 'S0'")[0]
    assert (r["purpose"], r["fetched_at"], r["last_seen_at"]) == ("Financial Results/Dividend", "t0", "t1")


class _Flaky:
    """A connection whose first `fails` statements raise `exc` (as Turso's HTTP client does)."""

    def __init__(self, inner, fails, exc):
        self.inner, self.fails, self.exc = inner, fails, exc

    def execute(self, sql, params=()):
        if self.fails:
            self.fails -= 1
            raise self.exc
        return self.inner.execute(sql, params)

    def commit(self):
        self.inner.commit()


def test_writes_retry_a_dropped_connection_but_not_an_sql_error():
    requests = pytest.importorskip("requests")
    conn = store.local()
    dropped = requests.exceptions.ConnectionError("Remote end closed connection without response")
    sql = f"INSERT OR IGNORE INTO {store.PROMPTS} (prompt_hash, version) VALUES (?, ?)"

    pauses = []
    store.write(_Flaky(conn, 2, dropped), sql, ["h1", "v9"], sleep=pauses.append)
    assert store.count(conn, store.PROMPTS) == 1 and pauses == [2.0, 4.0]

    with pytest.raises(requests.exceptions.ConnectionError):          # gives up after 3 attempts
        store.write(_Flaky(conn, 3, dropped), sql, ["h2", "v9"], sleep=lambda s: None)

    pauses = []
    with pytest.raises(sqlite3.OperationalError):                     # an SQL error is not retried
        store.write(_Flaky(conn, 1, sqlite3.OperationalError("no such table")), sql, ["h3", "v9"],
                    sleep=pauses.append)
    assert pauses == [] and store.count(conn, store.PROMPTS) == 1


def test_a_scored_row_survives_a_dropped_connection(monkeypatch):
    requests = pytest.importorskip("requests")
    monkeypatch.setattr(store, "RETRY_PAUSE_SECONDS", 0.0)
    conn = store.local()
    rec = {c: None for c in store.RESULT_COLS}
    rec.update(symbol="ABC", seq_id="1", prompt_hash="h", model_id="m", announced_at="2026-12-11T10:00:00",
               scope=["watchlist"], input_kind="pdf", checks=[], run_id="r", scored_at_ist="2026-12-15T01:00:00")
    store.save_result(_Flaky(conn, 1, requests.exceptions.ConnectionError("dropped")), rec)
    assert store.count(conn, store.MATERIALITY) == 1


def test_recheck_fills_details_missing_from_older_rows(cat_conn, ms_conn):
    M.run(SINCE, UNTIL, live=True, cat_conn=cat_conn, ms_conn=ms_conn, scope_map=SCOPE,
          generate=fake_generate(), now=NOW, out=quiet)
    ms_conn.execute(f"UPDATE {MAT} SET company = NULL, headline = NULL, attachment_url = NULL")
    result = M.recheck(ms_conn=ms_conn, cat_conn=cat_conn, out=quiet)
    assert result["filled"] == 3
    assert ms_conn.execute(f"SELECT COUNT(*) FROM {MAT} WHERE headline IS NULL").fetchone()[0] == 0


def test_daily_cap_and_limit(cat_conn, ms_conn, monkeypatch):
    monkeypatch.setattr(config, "DAILY_CALL_CAP", 2)
    gen = fake_generate()
    assert M.run(SINCE, UNTIL, live=True, limit=1, cat_conn=cat_conn, ms_conn=ms_conn,
                 scope_map=SCOPE, generate=gen, now=NOW, out=quiet)["called"] == 1
    assert M.run(SINCE, UNTIL, live=True, cat_conn=cat_conn, ms_conn=ms_conn,
                 scope_map=SCOPE, generate=gen, now=NOW, out=quiet)["called"] == 1   # cap of 2 reached
    assert M.run(SINCE, UNTIL, live=True, cat_conn=cat_conn, ms_conn=ms_conn,
                 scope_map=SCOPE, generate=gen, now=NOW, out=quiet)["called"] == 0


@pytest.mark.parametrize("exc, reason", [
    (QuotaExhausted("PerDay"), "daily quota"),
    (ModelDrift("served another model"), "model check failed"),
    (RuntimeError("HTTP 400"), "error"),
])
def test_stopping_errors_end_the_run_and_keep_earlier_rows(cat_conn, ms_conn, exc, reason):
    gen = fake_generate(fail_on=2, exc=exc)
    out = M.run(SINCE, UNTIL, live=True, cat_conn=cat_conn, ms_conn=ms_conn, scope_map=SCOPE,
                generate=gen, now=NOW, out=quiet)
    assert out["stored"] == 1 and out["stop_reason"].startswith(reason)


def test_transient_failure_is_left_for_the_next_run(cat_conn, ms_conn):
    gen = fake_generate(fail_on=1, exc=Transient("HTTP 503"))
    out = M.run(SINCE, UNTIL, live=True, cat_conn=cat_conn, ms_conn=ms_conn, scope_map=SCOPE,
                generate=gen, now=NOW, out=quiet)
    assert (out["called"], out["stored"], out["failed"]) == (3, 2, 1)
    retry = M.run(SINCE, UNTIL, live=True, cat_conn=cat_conn, ms_conn=ms_conn, scope_map=SCOPE,
                  generate=fake_generate(), now=NOW, out=quiet)
    assert retry["stored"] == 1


def test_an_interrupted_run_still_counts_against_the_daily_cap(cat_conn, ms_conn, monkeypatch):
    monkeypatch.setattr(config, "DAILY_CALL_CAP", 2)
    with pytest.raises(KeyboardInterrupt):
        M.run(SINCE, UNTIL, live=True, cat_conn=cat_conn, ms_conn=ms_conn, scope_map=SCOPE,
              generate=fake_generate(fail_on=2, exc=KeyboardInterrupt()), now=NOW, out=quiet)
    row = ms_conn.execute(f"SELECT called, stored, stop_reason FROM {RUNS}").fetchone()
    assert tuple(row) == (1, 1, "interrupted")
    assert M.run(SINCE, UNTIL, live=True, cat_conn=cat_conn, ms_conn=ms_conn, scope_map=SCOPE,
                 generate=fake_generate(), now=NOW, out=quiet)["called"] == 1   # 1 of 2 left today


def test_report_and_review_sample(cat_conn, ms_conn, tmp_path):
    M.run(SINCE, UNTIL, live=True, cat_conn=cat_conn, ms_conn=ms_conn, scope_map=SCOPE,
          generate=fake_generate(), now=NOW, out=quiet)
    rep = M.report(SINCE, UNTIL, ms_conn=ms_conn, out=quiet)
    assert rep["n"] == 3 and rep["checks"]["quote_not_in_text"] == 2
    path = M.review_sample(SINCE, UNTIL, n=2, ms_conn=ms_conn, cat_conn=cat_conn, path=tmp_path / "r.csv")
    lines = path.read_text().splitlines()
    assert len(lines) == 3 and lines[0].endswith("your_materiality,your_note")


# ── Transport ────────────────────────────────────────────────────────────────

class FakeResp:
    def __init__(self, status, payload=None, text=None):
        self.status_code = status
        self._payload = payload
        self.text = text if text is not None else json.dumps(payload or {})
        self.content = self.text.encode()
        self.ok = 200 <= status < 300

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def ok_payload(answer=GOOD, model="gemini-3.5-flash-lite", thoughts=0):
    return {"modelVersion": model,
            "usageMetadata": {"promptTokenCount": 1200, "candidatesTokenCount": 60,
                              "thoughtsTokenCount": thoughts},
            "candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}, "finishReason": "STOP"}]}


def fake_post(*responses):
    sent = []

    def post(url, headers=None, json=None, timeout=None):
        sent.append({"url": url, "headers": headers, "json": json})
        return responses[min(len(sent), len(responses)) - 1]

    post.sent = sent
    return post


def call(post, **kw):
    return transport.generate_json("prompt", P.RESPONSE_SCHEMA, api_key="k", post=post,
                                   sleep=kw.pop("sleep", lambda s: None), min_interval=0, **kw)


def test_transport_sends_structured_deterministic_request_and_reads_usage():
    post = fake_post(FakeResp(200, ok_payload()))
    reply = call(post)
    assert reply.data == GOOD and (reply.input_tokens, reply.output_tokens) == (1200, 60)
    req = post.sent[0]
    cfg = req["json"]["generationConfig"]
    assert cfg["temperature"] == 0 and cfg["responseMimeType"] == "application/json"
    assert cfg["responseSchema"] == P.RESPONSE_SCHEMA
    assert "gemini-3.5-flash-lite" in req["url"] and req["headers"] == {"x-goog-api-key": "k"}


@pytest.mark.parametrize("payload", [ok_payload(model="gemini-3.5-flash-lite-001"), ok_payload(thoughts=12)])
def test_transport_halts_on_a_different_model_or_thinking(payload):
    with pytest.raises(ModelDrift):
        call(fake_post(FakeResp(200, payload)))


def test_transport_daily_quota_stops_and_per_minute_limit_retries():
    with pytest.raises(QuotaExhausted):
        call(fake_post(FakeResp(429, {"error": {"message": "quota"}},
                                text='{"error": "GenerateRequestsPerDayPerProject"}')))
    slept = []
    minute = FakeResp(429, {"error": {"message": "rate", "details": [{"retryDelay": "7s"}]}})
    reply = call(fake_post(minute, FakeResp(200, ok_payload())), sleep=slept.append)
    assert reply.data == GOOD and 7.0 in slept


def test_transport_unusable_answers_and_missing_key(monkeypatch):
    bad = ok_payload()
    bad["candidates"][0]["content"]["parts"][0]["text"] = "not json"
    assert call(fake_post(FakeResp(200, bad))).data is None
    blocked = {"promptFeedback": {"blockReason": "SAFETY"}, "usageMetadata": {}}
    assert call(fake_post(FakeResp(200, blocked))).note == "prompt blocked: SAFETY"
    cut = ok_payload()
    cut["candidates"][0]["content"]["parts"][0]["text"] = '{"evidence_quote": "Revenue gr'
    cut["candidates"][0]["finishReason"] = "MAX_TOKENS"
    reply = call(fake_post(FakeResp(200, cut)))
    assert reply.data is None and reply.note == "cut_off_at_token_limit"
    monkeypatch.delenv(config.API_KEY_ENV, raising=False)
    with pytest.raises(RuntimeError, match=config.API_KEY_ENV):
        transport.generate_json("p", P.RESPONSE_SCHEMA, post=fake_post(FakeResp(200, ok_payload())))
