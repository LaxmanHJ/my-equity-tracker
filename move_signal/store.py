"""move_signal's tables, kept in Turso (the app's database) since 2026-12-14.

The tables are prefixed `move_signal_` because the database is shared with the
rest of the app. Results are keyed by NSE's own filing identity (symbol,
seq_id), not by CATALAN's local row id: that id is an autoincrement in a cache
rebuilt from the git archive, so it is not guaranteed to survive a rebuild.

Every function takes a DB-API connection: quant_engine's Turso client when
running for real, a local SQLite connection in tests (`local()`). Only SQL that
both understand is used, and rows come back as dicts either way.

Writes follow the repo's Turso discipline: one row per filing as it is scored
(each follows a model call that takes seconds, and a lost row would cost the
call again), and batched multi-row inserts, written serially, for bulk copies.

One-off copy of the pre-Turso local file:
    python3 -m move_signal.store --migrate-from move_signal/move_signal.db          # dry run
    python3 -m move_signal.store --migrate-from move_signal/move_signal.db --live
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple, Union

from move_signal import config

MATERIALITY = "move_signal_materiality"
PROMPTS = "move_signal_prompts"
RUNS = "move_signal_runs"
CALENDAR = "move_signal_events_calendar"
FETCHES = "move_signal_fetches"
DELIVERY = "move_signal_delivery"
DEALS = "move_signal_deals"
NSE_FILES = "move_signal_nse_files"

SCHEMA = (
    f"""CREATE TABLE IF NOT EXISTS {MATERIALITY} (
    symbol          TEXT NOT NULL,
    seq_id          TEXT NOT NULL,
    prompt_hash     TEXT NOT NULL,
    model_id        TEXT NOT NULL,
    announced_at    TEXT NOT NULL,     -- IST, as CATALAN stores it
    category        TEXT,
    scope           TEXT NOT NULL,     -- JSON list: holding / watchlist / nifty500
    input_kind      TEXT NOT NULL,     -- 'pdf' | 'headline'
    materiality     TEXT,              -- high | medium | low; NULL when unusable
    direction       TEXT,              -- up | down | unclear
    reason          TEXT,
    evidence_quote  TEXT,
    checks          TEXT NOT NULL,     -- JSON list of failed checks; [] when clean
    input_tokens    INTEGER,
    output_tokens   INTEGER,
    cost_usd        REAL,
    run_id          TEXT NOT NULL,
    scored_at_ist   TEXT NOT NULL,
    company         TEXT,              -- copied from CATALAN's store so readers
    headline        TEXT,              -- (the app's page) never need CATALAN
    attachment_url  TEXT,
    PRIMARY KEY (symbol, seq_id, prompt_hash, model_id)
)""",
    f"CREATE INDEX IF NOT EXISTS idx_{MATERIALITY}_announced ON {MATERIALITY}(announced_at)",
    f"""CREATE TABLE IF NOT EXISTS {PROMPTS} (
    prompt_hash     TEXT PRIMARY KEY,
    version         TEXT NOT NULL      -- v1, v2, ...
)""",
    f"""CREATE TABLE IF NOT EXISTS {RUNS} (
    run_id          TEXT PRIMARY KEY,
    started_at_ist  TEXT NOT NULL,
    finished_at_ist TEXT,
    model_id        TEXT NOT NULL,
    prompt_hash     TEXT NOT NULL,
    selected        INTEGER NOT NULL,
    called          INTEGER NOT NULL,
    stored          INTEGER NOT NULL,
    failed          INTEGER NOT NULL,
    input_tokens    INTEGER NOT NULL,
    output_tokens   INTEGER NOT NULL,
    cost_usd        REAL NOT NULL,
    stop_reason     TEXT
)""",
    # M2: NSE's event calendar, results meetings only. One row per stock and
    # meeting day; a moved meeting is a new row and the old one stops being seen.
    f"""CREATE TABLE IF NOT EXISTS {CALENDAR} (
    symbol          TEXT NOT NULL,
    event_date      TEXT NOT NULL,     -- board meeting day, YYYY-MM-DD
    purpose         TEXT NOT NULL,     -- NSE's purpose, e.g. 'Financial Results/Dividend'
    description     TEXT,              -- NSE's bm_desc
    company         TEXT,
    scope           TEXT,              -- JSON list: holding / watchlist / nifty500; [] = outside scope
    fetched_at      TEXT NOT NULL,     -- IST time the meeting was FIRST seen; never updated
    last_seen_at    TEXT NOT NULL,     -- IST time of the latest fetch that still listed it
    PRIMARY KEY (symbol, event_date)
)""",
    f"CREATE INDEX IF NOT EXISTS idx_{CALENDAR}_date ON {CALENDAR}(event_date)",
    # One row per live fetch, so "last fetched" moves even when a fetch finds
    # nothing new to save (a quiet month has no results meetings ahead).
    f"""CREATE TABLE IF NOT EXISTS {FETCHES} (
    source          TEXT NOT NULL,     -- 'event_calendar' (NSE, live) or 'event_calendar_file' (a saved response)
    fetched_at      TEXT NOT NULL,     -- IST
    window_from     TEXT,
    window_to       TEXT,
    rows_seen       INTEGER,           -- rows NSE returned
    rows_kept       INTEGER,           -- results meetings saved
    PRIMARY KEY (source, fetched_at)
)""",
    # M3: NSE's daily files (nse_daily.py), kept for the holdings and the watchlist only.
    f"""CREATE TABLE IF NOT EXISTS {DELIVERY} (
    symbol          TEXT NOT NULL,
    trade_date      TEXT NOT NULL,     -- the session, YYYY-MM-DD
    traded_qty      INTEGER,
    delivery_qty    INTEGER,
    delivery_pct    REAL,              -- share of the traded quantity marked for delivery, EQ series
    source          TEXT NOT NULL,     -- 'nse_mto' (NSE's file) or 'delivery_data' (copied once from the app's table)
    fetched_at      TEXT NOT NULL,     -- IST
    PRIMARY KEY (symbol, trade_date)
)""",
    f"""CREATE TABLE IF NOT EXISTS {DEALS} (
    trade_date      TEXT NOT NULL,
    symbol          TEXT NOT NULL,
    deal_type       TEXT NOT NULL,     -- 'bulk' | 'block'
    client_name     TEXT NOT NULL,
    side            TEXT NOT NULL,     -- 'BUY' | 'SELL', as NSE writes it
    quantity        INTEGER NOT NULL,
    price           REAL NOT NULL,
    fetched_at      TEXT NOT NULL,     -- IST
    PRIMARY KEY (trade_date, symbol, deal_type, client_name, side, quantity, price)
)""",
    # One row per NSE file and session, so a session without deals can be told
    # apart from one whose files were never fetched.
    f"""CREATE TABLE IF NOT EXISTS {NSE_FILES} (
    kind            TEXT NOT NULL,     -- 'delivery' | 'bulk' | 'block'
    session_date    TEXT NOT NULL,     -- the session the file is for, YYYY-MM-DD
    fetched_at      TEXT NOT NULL,     -- IST, the latest fetch
    rows_in_file    INTEGER,           -- NULL for history copied from delivery_data
    rows_kept       INTEGER NOT NULL,  -- rows for the stocks we watch
    note            TEXT,
    PRIMARY KEY (kind, session_date)
)""",
)

RESULT_COLS = ("symbol", "seq_id", "prompt_hash", "model_id", "announced_at", "category",
               "scope", "input_kind", "materiality", "direction", "reason", "evidence_quote",
               "checks", "input_tokens", "output_tokens", "cost_usd", "run_id", "scored_at_ist",
               "company", "headline", "attachment_url")
PROMPT_COLS = ("prompt_hash", "version")
RUN_COLS = ("run_id", "started_at_ist", "finished_at_ist", "model_id", "prompt_hash", "selected",
            "called", "stored", "failed", "input_tokens", "output_tokens", "cost_usd", "stop_reason")
CALENDAR_COLS = ("symbol", "event_date", "purpose", "description", "company", "scope", "fetched_at", "last_seen_at")
FETCH_COLS = ("source", "fetched_at", "window_from", "window_to", "rows_seen", "rows_kept")
DELIVERY_COLS = ("symbol", "trade_date", "traded_qty", "delivery_qty", "delivery_pct", "source", "fetched_at")
DEAL_COLS = ("trade_date", "symbol", "deal_type", "client_name", "side", "quantity", "price", "fetched_at")
NSE_FILE_COLS = ("kind", "session_date", "fetched_at", "rows_in_file", "rows_kept", "note")
# Columns added after a table first reached Turso; ensure_schema() adds them.
ADDED_COLUMNS = {CALENDAR: ("scope",)}
_KEY = "symbol = ? AND seq_id = ? AND prompt_hash = ? AND model_id = ?"

Conn = Any            # sqlite3.Connection, or quant_engine.data.turso_client.TursoConnection


# ── Plumbing ─────────────────────────────────────────────────────────────────

def query(conn: Conn, sql: str, params: Sequence = ()) -> List[Dict[str, Any]]:
    cur = conn.execute(sql, list(params))
    cols = [d[0] for d in (cur.description or ())]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def has_table(conn: Conn, name: str) -> bool:
    return bool(query(conn, "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)))


def count(conn: Conn, table: str) -> int:
    return int(query(conn, f"SELECT COUNT(*) AS n FROM {table}")[0]["n"])


def ensure_schema(conn: Conn) -> None:
    for stmt in SCHEMA:
        conn.execute(stmt)
    for table, cols in ADDED_COLUMNS.items():
        have = {r["name"] for r in query(conn, f"PRAGMA table_info({table})")}
        for col in cols:
            if col not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
    conn.commit()


def turso() -> Conn:
    """The app's Turso database. config has already loaded .env by import time."""
    from quant_engine.data.turso_client import connect as turso_connect
    return turso_connect()


def connect(create: bool = False, conn: Optional[Conn] = None) -> Optional[Conn]:
    """The store, in Turso unless a connection is given. create=True (a live
    run) makes any missing table. With create=False a store that hasn't been
    made yet returns None, so a dry run writes nothing anywhere."""
    conn = turso() if conn is None else conn
    if create:
        ensure_schema(conn)
        return conn
    return conn if has_table(conn, MATERIALITY) else None


def local(path: Union[str, Path] = ":memory:") -> sqlite3.Connection:
    """A SQLite store with the same tables, for tests and offline checks."""
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    ensure_schema(conn)
    return conn


WRITE_ATTEMPTS = 3
RETRY_PAUSE_SECONDS = 2.0


def _transient(exc: BaseException) -> bool:
    """A dropped or timed-out HTTP request to Turso, as opposed to an SQL error."""
    try:
        import requests
    except ImportError:                                  # pragma: no cover
        return False
    return isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.Timeout))


def write(conn: Conn, sql: str, params: Sequence = (), *,
          sleep: Optional[Callable[[float], None]] = None) -> None:
    """Run one write, retrying when the connection drops.

    Turso's HTTP endpoint sometimes closes a connection without answering
    (2026-12-15: a scoring run crashed that way after a paid model call). Every
    write in this module is an INSERT OR IGNORE, an upsert, or a REPLACE of a
    run's own row, so sending a statement twice can't duplicate anything, even
    if the first attempt had in fact gone through. SQL errors are not retried."""
    import time
    pause = time.sleep if sleep is None else sleep
    for attempt in range(1, WRITE_ATTEMPTS + 1):
        try:
            conn.execute(sql, list(params))
            conn.commit()
            return
        except Exception as exc:                         # noqa: BLE001
            if attempt == WRITE_ATTEMPTS or not _transient(exc):
                raise
            pause(RETRY_PAUSE_SECONDS * attempt)


def insert_many(conn: Conn, table: str, cols: Sequence[str], rows: Sequence[Sequence],
                *, chunk: Optional[int] = None, on_conflict: Optional[str] = None) -> int:
    """Multi-row INSERT OR IGNORE (or an upsert, given on_conflict), in chunks
    written one after another: about 1,500 rows a statement for narrow rows,
    fewer for wide ones, so a statement stays well under SQLite's variable cap."""
    if not rows:
        return 0
    per = chunk or max(1, min(1500, 30_000 // len(cols)))
    one = "(" + ", ".join("?" * len(cols)) + ")"
    verb = "INSERT" if on_conflict else "INSERT OR IGNORE"
    for i in range(0, len(rows), per):
        part = rows[i: i + per]
        sql = f"{verb} INTO {table} ({', '.join(cols)}) VALUES {', '.join([one] * len(part))}"
        write(conn, sql + (f" {on_conflict}" if on_conflict else ""), [v for r in part for v in r])
    return len(rows)


# ── M1 results ───────────────────────────────────────────────────────────────

def label_prompt(conn: Conn, prompt_hash: str, version: str) -> None:
    write(conn, f"INSERT OR IGNORE INTO {PROMPTS} (prompt_hash, version) VALUES (?, ?)", [prompt_hash, version])


def scored_keys(conn: Optional[Conn], prompt_hash: str, model_id: str) -> Set[Tuple[str, str]]:
    if conn is None:
        return set()
    rows = query(conn, f"SELECT symbol, seq_id FROM {MATERIALITY} WHERE prompt_hash = ? AND model_id = ?",
                 (prompt_hash, model_id))
    return {(r["symbol"], r["seq_id"]) for r in rows}


def calls_on(conn: Optional[Conn], day_ist: str) -> int:
    """Model calls already made on this IST day, failed ones included."""
    if conn is None:
        return 0
    rows = query(conn, f"SELECT COALESCE(SUM(called), 0) AS n FROM {RUNS} WHERE substr(started_at_ist, 1, 10) = ?",
                 (day_ist,))
    return int(rows[0]["n"])


def save_result(conn: Conn, rec: Dict) -> None:
    rec = dict(rec)
    rec["scope"] = json.dumps(list(rec.get("scope") or []))
    rec["checks"] = json.dumps(list(rec.get("checks") or []))
    write(conn, f"INSERT OR IGNORE INTO {MATERIALITY} ({', '.join(RESULT_COLS)}) "
                f"VALUES ({', '.join('?' * len(RESULT_COLS))})",
          [rec.get(c) for c in RESULT_COLS])


def save_run(conn: Conn, run: Dict) -> None:
    # REPLACE is safe here: one run writes its own row, and every column.
    write(conn, f"INSERT OR REPLACE INTO {RUNS} ({', '.join(RUN_COLS)}) "
                f"VALUES ({', '.join('?' * len(RUN_COLS))})",
          [run.get(c) for c in RUN_COLS])


def scored(conn: Conn, prompt_hash: str, model_id: str, since_iso: str, before_iso: str) -> List[Dict]:
    """One prompt's results announced in [since, before), newest first."""
    return query(conn, f"SELECT * FROM {MATERIALITY} WHERE prompt_hash = ? AND model_id = ? "
                       f"AND announced_at >= ? AND announced_at < ? ORDER BY announced_at DESC",
                 (prompt_hash, model_id, since_iso, before_iso))


def all_results(conn: Conn) -> List[Dict]:
    return query(conn, f"SELECT * FROM {MATERIALITY}")


def fill_details(conn: Conn, items: Sequence[Tuple]) -> None:
    """items: (company, headline, attachment_url, symbol, seq_id, prompt_hash, model_id)."""
    if items:
        conn.executemany(f"UPDATE {MATERIALITY} SET company = ?, headline = ?, attachment_url = ? WHERE {_KEY}",
                         [list(i) for i in items])
        conn.commit()


def set_checks(conn: Conn, items: Sequence[Tuple]) -> None:
    """items: (checks JSON, symbol, seq_id, prompt_hash, model_id)."""
    if items:
        conn.executemany(f"UPDATE {MATERIALITY} SET checks = ? WHERE {_KEY}", [list(i) for i in items])
        conn.commit()


# ── Copying the pre-Turso local file ─────────────────────────────────────────

LEGACY_TABLES = {"materiality": (MATERIALITY, RESULT_COLS, ("symbol", "seq_id", "prompt_hash", "model_id")),
                 "prompts": (PROMPTS, PROMPT_COLS, ("prompt_hash",)),
                 "runs": (RUNS, RUN_COLS, ("run_id",))}


def migrate_local_file(path: Union[str, Path], conn: Optional[Conn] = None, *, live: bool = False,
                       out: Callable[[str], None] = print) -> Dict[str, Dict[str, int]]:
    """Copy the old local file's tables into the store. INSERT OR IGNORE, so a
    second run adds nothing; then checks that every old row's key is there."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(p)
    src = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    plan = []
    for old, (new, cols, key) in LEGACY_TABLES.items():
        have = {r[1] for r in src.execute(f"PRAGMA table_info({old})")}
        if not have:
            out(f"  {old}: not in {p.name}, skipped")
            continue
        use = [c for c in cols if c in have]
        rows = [tuple(r) for r in src.execute(f"SELECT {', '.join(use)} FROM {old}")]
        missing = [c for c in cols if c not in have]
        out(f"  {old} -> {new}: {len(rows)} rows" + (f" (no {', '.join(missing)}: left empty)" if missing else ""))
        plan.append((new, use, key, rows))
    if not live:
        out("  dry run: nothing written. Add --live to copy.")
        return {new: {"local": len(rows)} for new, _, _, rows in plan}

    conn = connect(create=True, conn=conn)
    result = {}
    for new, use, key, rows in plan:
        before = count(conn, new)
        insert_many(conn, new, use, rows, chunk=100)       # wide rows of text: small statements
        idx = [use.index(k) for k in key]
        there = {tuple(r[k] for k in key) for r in query(conn, f"SELECT {', '.join(key)} FROM {new}")}
        absent = [r for r in rows if tuple(r[i] for i in idx) not in there]
        result[new] = {"local": len(rows), "before": before, "after": count(conn, new), "absent": len(absent)}
        out(f"  {new}: {before} -> {result[new]['after']} rows; old rows not found after copy: {len(absent)}")
        if absent:
            raise RuntimeError(f"{len(absent)} rows of {new} did not arrive; nothing deleted, safe to rerun")
    return result


def main(argv: Optional[Sequence[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="move_signal store tools (dry run by default)")
    ap.add_argument("--migrate-from", type=Path, metavar="FILE",
                    help=f"copy an old local file into Turso (the old default was {config.LEGACY_DB_PATH})")
    ap.add_argument("--live", action="store_true", help="write to Turso")
    args = ap.parse_args(argv)
    if args.migrate_from:
        migrate_local_file(args.migrate_from, live=args.live)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
