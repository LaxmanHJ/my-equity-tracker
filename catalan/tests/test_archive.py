"""The committed archive — the system of record.

GitHub Actions runners are ephemeral and Turso writes are blocked, so the
NDJSON under ``catalan/data/forward_log/`` is the only durable copy of the
forward log. If the round-trip loses or reorders rows, the study loses evidence
it cannot recollect, so these tests are about durability rather than features.
"""
from __future__ import annotations

import gzip
import json
from datetime import date, datetime

import pytest

from catalan.data import archive
from catalan.data.store import store


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Isolated archive dirs + store, so tests never touch the real corpus."""
    monkeypatch.setattr(archive, "ANNOUNCEMENTS_DIR", tmp_path / "announcements")
    monkeypatch.setattr(archive, "SCORES_DIR", tmp_path / "scores")
    monkeypatch.setattr(archive, "PDF_TEXT_DIR", tmp_path / "pdf_text")
    monkeypatch.setattr(archive, "MODEL_CHECK_DIR", tmp_path / "model_checks")
    conn = store(tmp_path / "t.db")
    now = datetime.now().isoformat(timespec="seconds")
    conn.executemany(
        "INSERT INTO announcements (symbol, isin, company, announced_at, headline, "
        "category, industry, seq_id, source, ingested_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'nse_announcements', ?)",
        [
            ("RELIANCE", "INE002A01018", "Reliance Industries Limited",
             "2026-08-07T18:00:00", "Board approves demerger", "Board Meeting Outcome",
             "Refineries", "s1", now),
            ("TCS", "INE467B01029", "Tata Consultancy Services Limited",
             "2026-08-07T19:00:00", "Q1 revenue up 12 percent", "Board Meeting Outcome",
             "IT", "s2", now),
        ],
    )
    conn.execute(
        "INSERT INTO scores (announcement_id, model_id, prompt_hash, effort, score, "
        "rationale, run_id, scored_at) VALUES (1, 'm1', 'h1', NULL, 1, 'good', "
        "'run-1', '2026-08-10T09:00:00')"
    )
    conn.commit()
    yield conn, tmp_path
    conn.close()


def test_export_writes_gzipped_ndjson(env):
    conn, tmp = env
    assert archive.export_announcements("2026-08-07", conn=conn) == 2

    path = tmp / "announcements" / "2026-08-07.ndjson.gz"
    assert path.exists()
    with gzip.open(path, "rt") as fh:
        rows = [json.loads(ln) for ln in fh if ln.strip()]
    assert {r["symbol"] for r in rows} == {"RELIANCE", "TCS"}
    assert rows[0]["headline"] == "Board approves demerger"


def test_export_is_idempotent(env):
    conn, _ = env
    assert archive.export_announcements("2026-08-07", conn=conn) == 2
    assert archive.export_announcements("2026-08-07", conn=conn) == 0


def test_repeat_export_is_byte_identical(env):
    """A no-op re-run must not produce a spurious git diff — otherwise every
    scheduled run commits noise and the commit timestamps stop meaning anything."""
    conn, tmp = env
    archive.export_announcements("2026-08-07", conn=conn)
    path = tmp / "announcements" / "2026-08-07.ndjson.gz"
    before = path.read_bytes()
    archive.export_announcements("2026-08-07", conn=conn)
    assert path.read_bytes() == before


def test_enrichment_fills_missing_fields_only(env, tmp_path):
    """A schema addition must be able to backfill rows already archived — but
    it must never change a value the archive already recorded, or the git
    timestamps stop being evidence of what was known when."""
    path = tmp_path / "announcements" / "2026-08-07.ndjson.gz"

    archive._append_ndjson(path, [
        {"symbol": "RELIANCE", "seq_id": "s1", "headline": "original",
         "attachment_url": None},
    ], ("symbol", "seq_id"))

    result = archive._append_ndjson(path, [
        {"symbol": "RELIANCE", "seq_id": "s1", "headline": "TAMPERED",
         "attachment_url": "https://nsearchives.nseindia.com/x.pdf"},
    ], ("symbol", "seq_id"))

    assert result == {"added": 0, "enriched": 1}
    rows = archive.read_ndjson(path)
    assert len(rows) == 1
    assert rows[0]["attachment_url"].endswith("x.pdf")   # missing field filled
    assert rows[0]["headline"] == "original"             # recorded claim untouched


def test_enrichment_preserves_row_order(env, tmp_path):
    path = tmp_path / "announcements" / "2026-08-07.ndjson.gz"
    archive._append_ndjson(path, [
        {"symbol": "AAA", "seq_id": "1", "attachment_url": None},
        {"symbol": "BBB", "seq_id": "2", "attachment_url": None},
    ], ("symbol", "seq_id"))
    archive._append_ndjson(path, [
        {"symbol": "BBB", "seq_id": "2", "attachment_url": "u2"},
        {"symbol": "AAA", "seq_id": "1", "attachment_url": "u1"},
    ], ("symbol", "seq_id"))
    assert [r["symbol"] for r in archive.read_ndjson(path)] == ["AAA", "BBB"]


def test_scores_are_keyed_by_symbol_and_seq_not_row_id(env):
    """Local integer ids are an artefact of one machine's ingest order and
    would not survive a rebuild elsewhere."""
    conn, tmp = env
    archive.export_scores("2026-08-10", conn=conn)
    with gzip.open(tmp / "scores" / "2026-08-10.ndjson.gz", "rt") as fh:
        row = json.loads(fh.readline())
    assert row["symbol"] == "RELIANCE"
    assert row["seq_id"] == "s1"
    assert "announcement_id" not in row


def test_no_file_is_created_for_an_empty_day(env):
    conn, tmp = env
    assert archive.export_announcements("2026-01-01", conn=conn) == 0
    assert not (tmp / "announcements" / "2026-01-01.ndjson.gz").exists()


def test_round_trip_reconstructs_the_store(env, tmp_path):
    """The disaster-recovery path: archive alone must rebuild everything."""
    conn, _ = env
    archive.export_announcements("2026-08-07", conn=conn)
    archive.export_scores("2026-08-10", conn=conn)

    fresh = store(tmp_path / "rebuilt.db")
    try:
        archive.rebuild(conn=fresh)
        assert fresh.execute("SELECT count(*) FROM announcements").fetchone()[0] == 2
        assert fresh.execute("SELECT count(*) FROM scores").fetchone()[0] == 1
        # The score must re-attach to the right announcement after renumbering.
        sym = fresh.execute(
            "SELECT a.symbol FROM scores s JOIN announcements a ON a.id = s.announcement_id"
        ).fetchone()[0]
        assert sym == "RELIANCE"
    finally:
        fresh.close()


def test_rebuild_is_idempotent(env, tmp_path):
    conn, _ = env
    archive.export_announcements("2026-08-07", conn=conn)
    fresh = store(tmp_path / "r2.db")
    try:
        archive.rebuild(conn=fresh)
        archive.rebuild(conn=fresh)
        assert fresh.execute("SELECT count(*) FROM announcements").fetchone()[0] == 2
    finally:
        fresh.close()


def test_orphan_score_is_skipped_not_crashed(env, tmp_path, caplog):
    """An archived score whose announcement is missing must warn, not abort the
    whole rebuild — one bad row cannot cost the rest of the corpus."""
    conn, tmp = env
    archive.export_scores("2026-08-10", conn=conn)   # announcements NOT exported

    fresh = store(tmp_path / "r3.db")
    try:
        result = archive.rebuild(conn=fresh)
        assert result["scores_in_store"] == 0
    finally:
        fresh.close()


def test_a_failed_call_row_does_not_shadow_the_later_real_verdict(env):
    """The 2026-08 outage left empty rows in the archive, each followed days
    later by a real verdict. Rebuild must keep the verdict, or the announcement
    looks unscored and is paid for again on every run (1,334 were, 16-17 times)."""
    from catalan.scoring import scorer

    conn, tmp = env
    archive.export_announcements("2026-08-07", conn=conn)
    rows = [  # TCS: empty failed-call row first, then two real runs
        {"symbol": "TCS", "seq_id": "s2", "model_id": "m1", "prompt_hash": scorer.prompt_hash(),
         "effort": None, "score": None, "rationale": None,
         "run_id": "run-outage", "scored_at": "2026-08-15T04:17:21"},
        {"symbol": "TCS", "seq_id": "s2", "model_id": "m1", "prompt_hash": scorer.prompt_hash(),
         "effort": None, "score": 1, "rationale": "strong quarter",
         "run_id": "run-real", "scored_at": "2026-08-20T01:19:42"},
        {"symbol": "TCS", "seq_id": "s2", "model_id": "m1", "prompt_hash": scorer.prompt_hash(),
         "effort": None, "score": -1, "rationale": "a later re-score",
         "run_id": "run-dup", "scored_at": "2026-08-21T04:28:11"},
    ]
    for r in rows:
        archive._append_ndjson(tmp / "scores" / f"{r['scored_at'][:10]}.ndjson.gz", [r],
                               ("symbol", "seq_id", "model_id", "prompt_hash"))

    fresh = store(tmp / "rebuilt.db")
    archive.rebuild(conn=fresh)
    got = fresh.execute(
        "SELECT s.score, s.rationale, s.run_id FROM scores s JOIN announcements a "
        "ON a.id = s.announcement_id WHERE a.symbol = 'TCS'").fetchall()
    assert [tuple(g) for g in got] == [(1, "strong quarter", "run-real")]
    still_pending = scorer.pending("m1", conn=fresh, apply_filters=False)
    assert "TCS" not in {r["symbol"] for r in still_pending}
    fresh.close()


def test_score_temperature_survives_the_round_trip(env):
    conn, tmp = env
    conn.execute("INSERT INTO scores (announcement_id, model_id, prompt_hash, effort, score, "
                 "rationale, run_id, scored_at, temperature) VALUES (2, 'm1', 'h1', NULL, -1, "
                 "'weak', 'run-2', '2026-10-02T09:00:00', 0.0)")
    conn.commit()
    archive.export_announcements("2026-08-07", conn=conn)
    archive.export_scores("2026-08-10", conn=conn)
    archive.export_scores("2026-10-02", conn=conn)
    fresh = store(tmp / "rebuilt.db")
    archive.rebuild(conn=fresh)
    got = dict(fresh.execute("SELECT run_id, temperature FROM scores").fetchall())
    assert got == {"run-1": None, "run-2": 0.0}, "old rows stay NULL; new rows keep 0.0"
    fresh.close()


def _touch(*days):
    archive.ANNOUNCEMENTS_DIR.mkdir(exist_ok=True)
    for d in days:
        gzip.open(archive.ANNOUNCEMENTS_DIR / f"{d}.ndjson.gz", "wt").close()


def test_missing_days_are_listed_newest_first(env):
    _touch("2026-10-26", "2026-10-28", "2026-10-30")
    assert archive.missing_days(date(2026, 10, 31)) == [
        date(2026, 10, 31), date(2026, 10, 29), date(2026, 10, 27)]


def test_the_pilot_and_declared_losses_do_not_count_as_missing(env, monkeypatch):
    """The empty archive would report every day; only counted days are reported."""
    monkeypatch.setattr(archive, "DECLARED_LOST", frozenset({"2026-10-27"}))
    assert archive.missing_days(date(2026, 10, 28)) == [date(2026, 10, 28), date(2026, 10, 26)]


def test_the_missing_command_fails_while_a_day_is_missing(env, monkeypatch, capsys):
    monkeypatch.setattr(archive, "today_ist", lambda: "2026-10-30")
    monkeypatch.setattr("sys.argv", ["archive", "--missing"])
    _touch("2026-10-26", "2026-10-28")                  # the 29th is not due until today's run
    with pytest.raises(SystemExit) as stop:
        archive.main()
    assert stop.value.code == 1 and capsys.readouterr().out.split() == ["2026-10-27"]
    _touch("2026-10-27")
    with pytest.raises(SystemExit) as stop:
        archive.main()
    assert stop.value.code == 0
