"""Load the Move Signal page in the real app and check that it shows data.

Starts the server on a spare port with a throwaway database holding one sample
filing and one sample results meeting, opens the page in headless Chrome, checks
that every sample text is on it, and saves a screenshot to look at. The live
Turso database is never used, and nothing is installed.

Exit code: 0 passed, 1 failed, 2 not run (no Chrome or Chromium on this machine).
"""
from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SHELL_ENV = dict(os.environ)          # taken before the import below, which loads .env
sys.path.insert(0, str(ROOT))

from move_signal import store  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
CHROMES = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
           "google-chrome", "chromium", "chromium-browser", "chrome")
FILING = {"symbol": "SAMPLEFILING", "company": "Sample company", "headline": "Sample headline",
          "category": "Sample category", "reason": "Sample reason", "evidence_quote": "Sample quote"}
MEETING = "SAMPLEMEETING"
SCREENSHOT = Path(tempfile.gettempdir()) / "move-signal-page.png"      # one file, overwritten each run


def seed(path: Path) -> None:
    now = datetime.now(IST).isoformat(timespec="seconds")
    conn = store.local(path)
    store.save_result(conn, {
        **FILING, "seq_id": "1", "prompt_hash": "sample", "model_id": "sample",
        "announced_at": now[:19], "scope": ["watchlist"], "input_kind": "pdf",
        "materiality": "high", "direction": "up", "cost_usd": 0.0,
        "run_id": "sample", "scored_at_ist": now})
    meeting = dict.fromkeys(store.CALENDAR_COLS)
    meeting.update(symbol=MEETING, event_date=now[:10], purpose="Financial Results",
                   scope='["watchlist"]', fetched_at=now, last_seen_at=now)
    store.insert_many(conn, store.CALENDAR, store.CALENDAR_COLS, [tuple(meeting.values())])
    fetch = dict.fromkeys(store.FETCH_COLS)
    fetch.update(source="event_calendar", fetched_at=now)
    store.insert_many(conn, store.FETCHES, store.FETCH_COLS, [tuple(fetch.values())])
    conn.commit()
    conn.close()


def wait_until_up(url: str, server: subprocess.Popen) -> bool:
    for _ in range(60):
        if server.poll() is not None:
            return False
        try:
            urllib.request.urlopen(url, timeout=2)
            return True
        except OSError:
            time.sleep(0.5)
    return False


def problems(page: str) -> list:
    absent = [text for text in (*FILING.values(), MEETING) if text not in page]
    broken = [text for text in ("NaN", "undefined") if text in page]
    return [f"not on the page: {', '.join(absent)}"] * bool(absent) + \
           [f"on the page: {', '.join(broken)}"] * bool(broken)


def main() -> int:
    chrome = next(filter(None, map(shutil.which, CHROMES)), None)
    if not chrome:
        print("NOT RUN: no Chrome or Chromium found, so the page was not loaded")
        return 2

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))    # so the server is stopped below
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    with tempfile.TemporaryDirectory() as tmp:
        db, log = Path(tmp) / "sample.db", Path(tmp) / "server.log"
        seed(db)
        # The app must not reach the live database: these win over .env, and
        # DOTENV_CONFIG_PATH keeps .env from overriding them.
        env = {**SHELL_ENV, "PORT": str(port), "TURSO_DATABASE_URL": f"file:{db}",
               "TURSO_AUTH_TOKEN": "", "ENABLE_LOCAL_CRON": "0", "DOTENV_CONFIG_PATH": os.devnull}
        with open(log, "w") as out:
            server = subprocess.Popen(["node", "src/server.js"], cwd=ROOT, env=env,
                                      stdout=out, stderr=subprocess.STDOUT)
        try:
            base = f"http://127.0.0.1:{port}"
            if not wait_until_up(f"{base}/health", server):
                print("FAILED: the server did not start\n" + log.read_text()[-2000:])
                return 1
            root = ["--no-sandbox"] if os.geteuid() == 0 else []     # Chrome refuses root otherwise
            SCREENSHOT.unlink(missing_ok=True)
            page = subprocess.run(
                [chrome, "--headless=new", "--disable-gpu", *root, f"--user-data-dir={tmp}/chrome",
                 "--virtual-time-budget=10000", "--window-size=1400,900",
                 f"--screenshot={SCREENSHOT}", "--dump-dom", f"{base}/move-signal.html"],
                capture_output=True, text=True, timeout=90).stdout
        finally:
            server.terminate()
            server.wait(timeout=10)

        found = problems(page)
        if found:
            print(f"FAILED: {'; '.join(found)}\n" + log.read_text()[-2000:])
            return 1
    print("PASSED: every sample text is on the Move Signal page")
    print(f"Screenshot: {SCREENSHOT}" if SCREENSHOT.exists() else "No screenshot was saved")
    return 0


if __name__ == "__main__":
    sys.exit(main())
