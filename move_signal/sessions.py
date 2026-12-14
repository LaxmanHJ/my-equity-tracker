"""NSE trading days: weekdays that are not exchange holidays.

Holidays come from move_signal/nse_holidays.json, written from NSE's own list
(holiday-master API, equities segment). A year missing from that file counts
weekdays only; `Holidays.covers()` says so, so callers can warn instead of
silently miscounting.

    python3 -m move_signal.sessions                     # years covered, and the next 3 sessions
    python3 -m move_signal.sessions --refresh            # dry run: ask NSE, show what would change
    python3 -m move_signal.sessions --refresh --live     # add NSE's new dates to the file
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from move_signal import config

HOLIDAYS_PATH = config.ROOT / "nse_holidays.json"
HOLIDAY_URL = "https://www.nseindia.com/api/holiday-master"
NOTE = ("Until a year is listed here it counts weekdays only. "
        "Update with: python3 -m move_signal.sessions --refresh --live")
IST = ZoneInfo("Asia/Kolkata")


@dataclass(frozen=True)
class Holidays:
    dates: FrozenSet[str]
    years: FrozenSet[int]

    def covers(self, d: date) -> bool:
        return d.year in self.years


def load(path: Path = HOLIDAYS_PATH) -> Holidays:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Holidays(frozenset(h["date"] for h in data.get("holidays", [])),
                    frozenset(int(y) for y in data.get("years", [])))


def is_session(d: date, hol: Holidays) -> bool:
    return d.weekday() < 5 and d.isoformat() not in hol.dates


def next_sessions(start: date, n: int, hol: Holidays) -> List[date]:
    """The first n trading days on or after start."""
    out, d = [], start
    while len(out) < n:
        if is_session(d, hol):
            out.append(d)
        d += timedelta(days=1)
    return out


def last_sessions(end: date, n: int, hol: Holidays) -> List[date]:
    """The last n trading days on or before end, oldest first."""
    out, d = [], end
    while len(out) < n:
        if is_session(d, hol):
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


# ── Refreshing the file from NSE ─────────────────────────────────────────────

def merge(current: Dict, nse: Dict, fetched_on: date) -> Dict:
    """Add NSE's equities-segment dates to the file's, keeping every year already there."""
    by_date = {h["date"]: h for h in current.get("holidays", [])}
    for h in nse.get("CM", []):
        d = datetime.strptime(str(h["tradingDate"]).strip(), "%d-%b-%Y").date().isoformat()
        by_date[d] = {"date": d, "name": str(h.get("description", "")).strip()}
    holidays = sorted(by_date.values(), key=lambda h: h["date"])
    return {"source": f"NSE holiday-master API (type=trading), segment CM (equities), last fetched {fetched_on}",
            "years": sorted({int(h["date"][:4]) for h in holidays}), "note": NOTE, "holidays": holidays}


def refresh(*, live: bool = False, path: Path = HOLIDAYS_PATH, session=None, out=print) -> Tuple[List[str], Dict]:
    from catalan.data.collect_daily import nse_session
    s = session or nse_session()
    r = s.get(HOLIDAY_URL, params={"type": "trading"}, timeout=30)
    if r.status_code in (403, 429):
        raise RuntimeError(f"NSE answered HTTP {r.status_code}; not retrying. Try again later.")
    r.raise_for_status()
    current = json.loads(Path(path).read_text(encoding="utf-8"))
    merged = merge(current, r.json(), datetime.now(IST).date())
    added = sorted(set(h["date"] for h in merged["holidays"]) - set(h["date"] for h in current["holidays"]))
    out(f"years covered: {current['years']} -> {merged['years']}; new dates: {added or 'none'}")
    if live:
        Path(path).write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
        out(f"wrote {path}")
    else:
        out("dry run: file unchanged. Add --live to write it.")
    return added, merged


def main(argv: Optional[Sequence[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="NSE trading days (holidays from move_signal/nse_holidays.json)")
    ap.add_argument("--refresh", action="store_true", help="ask NSE for its holiday list (one request)")
    ap.add_argument("--live", action="store_true", help="with --refresh: write the file")
    args = ap.parse_args(argv)
    if args.refresh:
        refresh(live=args.live)
        return
    hol = load()
    today = datetime.now(IST).date()
    print(f"holiday years covered: {sorted(hol.years)}")
    print("next 3 sessions:", ", ".join(f"{d:%a %d %b}" + ("" if hol.covers(d) else " (holidays unknown)")
                                         for d in next_sessions(today, 3, hol)))


if __name__ == "__main__":
    main()
