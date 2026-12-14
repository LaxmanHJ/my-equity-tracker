"""Settings for the move-signal module.

Everything a run depends on lives here, so a changed setting is visible in one
place. The prompt and its hash live in prompt.py.
"""
from __future__ import annotations

import os
from pathlib import Path

try:                                    # the repo's .env holds the API keys
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
except ImportError:                     # pragma: no cover - dotenv is in every requirements file
    pass

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parent

# Results live in Turso (store.py) since 2026-12-14. This was the local SQLite
# file used before that (gitignored); it is only read, by
# `python3 -m move_signal.store --migrate-from`, and kept as a backup.
LEGACY_DB_PATH = ROOT / "move_signal.db"
WATCHLIST_PATH = ROOT / "watchlist.json"
PORTFOLIO_JS = REPO_ROOT / "src" / "config" / "portfolio.js"
REVIEW_DIR = ROOT / "review"

# ── Model ────────────────────────────────────────────────────────────────────
# The same model CATALAN validated (served version matches the name, no
# thinking tokens, accepts temperature 0), called with its OWN key so this
# module can never spend CATALAN's free daily quota. There is deliberately no
# fallback to GEMINI_API_KEY.
MODEL_ID = os.getenv("MOVE_SIGNAL_MODEL", "gemini-3.5-flash-lite")
API_KEY_ENV = "MOVE_SIGNAL_GEMINI_API_KEY"
TEMPERATURE = 0.0
MAX_OUTPUT_TOKENS = 256
MIN_INTERVAL_SECONDS = float(os.getenv("MOVE_SIGNAL_MIN_INTERVAL", "4.5"))
TIMEOUT_SECONDS = 60
MAX_RETRIES = 4

# List price, USD per million tokens (Gemini 3.5 Flash-Lite, paid tier).
# Printed on every run; on the free tier the real charge is zero.
PRICE_IN_PER_M = 0.30
PRICE_OUT_PER_M = 2.50
EST_OUTPUT_TOKENS = 90          # dry-run estimate per call

# At most this many model calls per IST calendar day (handoff: start at 300).
DAILY_CALL_CAP = int(os.getenv("MOVE_SIGNAL_DAILY_CAP", "300"))

# ── Input ────────────────────────────────────────────────────────────────────
# CATALAN stores the first 3 pages of each PDF (median ~3,200 characters).
# The cap only trims the rare very long ones.
MAX_DOC_CHARS = 15_000

# Procedural categories skipped before any call, on top of CATALAN's own
# exclusions (trading window, newspaper copies, takeover disclosures) and its
# near-duplicate filter. Exact NSE `desc` strings.
SKIP_CATEGORIES = (
    "Analysts/Institutional Investor Meet/Con. Call Updates",
    "Certificate under SEBI (Depositories and Participants) Regulations, 2018",
    "Structural Digital Database",
)
