"""The module's one local SQLite file (move_signal/move_signal.db, gitignored).

Results are keyed by NSE's own filing identity (symbol, seq_id), not by
CATALAN's local row id: that id is an autoincrement in a cache rebuilt from
the git archive, so it is not guaranteed to survive a rebuild.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Dict, Optional, Set, Tuple, Union

from move_signal import config

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS materiality (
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
);
CREATE INDEX IF NOT EXISTS idx_materiality_announced ON materiality(announced_at);

CREATE TABLE IF NOT EXISTS prompts (
    prompt_hash     TEXT PRIMARY KEY,
    version         TEXT NOT NULL      -- v1, v2, ...
);

CREATE TABLE IF NOT EXISTS runs (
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
);
"""

RESULT_COLS = ("symbol", "seq_id", "prompt_hash", "model_id", "announced_at", "category",
               "scope", "input_kind", "materiality", "direction", "reason", "evidence_quote",
               "checks", "input_tokens", "output_tokens", "cost_usd", "run_id", "scored_at_ist",
               "company", "headline", "attachment_url")
# Columns added after the first release; connect() adds them to older files.
ADDED_COLUMNS = {"materiality": ("company", "headline", "attachment_url")}
RUN_COLS = ("run_id", "started_at_ist", "finished_at_ist", "model_id", "prompt_hash", "selected",
            "called", "stored", "failed", "input_tokens", "output_tokens", "cost_usd", "stop_reason")


def connect(path: Optional[Union[str, Path]] = None, create: bool = True) -> Optional[sqlite3.Connection]:
    """Open the store. With create=False a missing file returns None, so a dry
    run can read the cache without creating anything on disk."""
    p = str(path or config.DB_PATH)
    if not create and p != ":memory:" and not Path(p).exists():
        return None
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    for table, cols in ADDED_COLUMNS.items():
        have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col in cols:
            if col not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
    conn.commit()
    return conn


def label_prompt(conn: sqlite3.Connection, prompt_hash: str, version: str) -> None:
    conn.execute("INSERT OR IGNORE INTO prompts (prompt_hash, version) VALUES (?, ?)", (prompt_hash, version))
    conn.commit()


def scored_keys(conn: Optional[sqlite3.Connection], prompt_hash: str, model_id: str) -> Set[Tuple[str, str]]:
    if conn is None:
        return set()
    rows = conn.execute("SELECT symbol, seq_id FROM materiality WHERE prompt_hash = ? AND model_id = ?",
                        (prompt_hash, model_id))
    return {(r["symbol"], r["seq_id"]) for r in rows}


def calls_on(conn: Optional[sqlite3.Connection], day_ist: str) -> int:
    """Model calls already made on this IST day, failed ones included."""
    if conn is None:
        return 0
    row = conn.execute("SELECT COALESCE(SUM(called), 0) AS n FROM runs WHERE substr(started_at_ist, 1, 10) = ?",
                       (day_ist,)).fetchone()
    return int(row["n"])


def save_result(conn: sqlite3.Connection, rec: Dict) -> None:
    rec = dict(rec)
    rec["scope"] = json.dumps(list(rec.get("scope") or []))
    rec["checks"] = json.dumps(list(rec.get("checks") or []))
    conn.execute(f"INSERT OR IGNORE INTO materiality ({', '.join(RESULT_COLS)}) "
                 f"VALUES ({', '.join('?' * len(RESULT_COLS))})",
                 tuple(rec.get(c) for c in RESULT_COLS))
    conn.commit()


def save_run(conn: sqlite3.Connection, run: Dict) -> None:
    conn.execute(f"INSERT OR REPLACE INTO runs ({', '.join(RUN_COLS)}) "
                 f"VALUES ({', '.join('?' * len(RUN_COLS))})",
                 tuple(run.get(c) for c in RUN_COLS))
    conn.commit()
