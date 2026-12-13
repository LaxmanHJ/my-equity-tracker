"""
Data Sync Router — EOD gap-fill + table freshness reporting.

Born out of the 2026-06-10 staleness incident: sector_indices and
delivery_data sat frozen at 2026-03-27 for 2.5 months while live scoring
silently ffilled the last known values, so nothing ever errored. These
endpoints make the Force Sync button self-healing:

  POST /api/sync/eod        gap-fill sector_indices + delivery_data from
                            each table's MAX(date)+1 through today.
  GET  /api/data/freshness  per-table max date + business-day lag + stale
                            flag, for the Force Sync response / dashboard.
  POST /api/sync/vix        today's India VIX into market_regime.
  POST /api/sync/fii        FII/DII cash flows into market_regime (live +
                            mirror gap-fill).

Gap-fill is idempotent (NSE archive fetch + UPSERT per date) and bounded by
MAX_GAP_DAYS per press so a months-long gap can't hang the button — repeated
presses converge.
"""
import logging
from datetime import date, timedelta

import numpy as np
from fastapi import APIRouter

from quant_engine.data.turso_client import connect

router = APIRouter(prefix="/api", tags=["data_sync"])
logger = logging.getLogger(__name__)

MAX_GAP_DAYS = 30          # calendar days of gap-fill per press
STALE_BUSINESS_DAYS = 2    # lag > this → stale (NSE EOD files publish in the evening)

# (label, SQL returning a single max-date string YYYY-MM-DD...)
FRESHNESS_QUERIES = [
    ("price_history",    "SELECT MAX(date) FROM price_history"),
    ("sector_indices",   "SELECT MAX(date) FROM sector_indices"),
    ("delivery_data",    "SELECT MAX(date) FROM delivery_data"),
    ("intraday_candles", "SELECT MAX(ts) FROM intraday_candles"),
    ("india_vix",        "SELECT MAX(date) FROM market_regime WHERE india_vix IS NOT NULL"),
    ("fii_net_cash",     "SELECT MAX(date) FROM market_regime WHERE fii_net_cash IS NOT NULL"),
    ("oi_buildup",       "SELECT MAX(date) FROM oi_buildup"),
    ("pcr_history",      "SELECT MAX(date) FROM pcr_history"),
    ("iv_daily",         "SELECT MAX(date) FROM iv_daily"),
]


def _max_date(conn, sql: str):
    cur = conn.cursor()
    cur.execute(sql)
    rows = cur.fetchall()
    val = rows[0][0] if rows and rows[0] else None
    return str(val)[:10] if val else None


def _business_lag(max_date_str: str) -> int:
    """Business days between a table's max date and today (holiday-naive)."""
    return int(np.busday_count(max_date_str, str(date.today())))


@router.get("/data/freshness")
def data_freshness():
    """
    Report max(date), business-day lag, and stale flag for every monitored
    feature table. `stale` means live features built from that table are
    running on forward-filled values.
    """
    conn = connect()
    try:
        tables = {}
        any_stale = False
        for label, sql in FRESHNESS_QUERIES:
            try:
                md = _max_date(conn, sql)
                lag = _business_lag(md) if md else None
                stale = (lag is None) or (lag > STALE_BUSINESS_DAYS)
                any_stale = any_stale or stale
                tables[label] = {"max_date": md, "lag_business_days": lag, "stale": stale}
            except Exception as exc:  # noqa: BLE001 — one broken table shouldn't hide the rest
                tables[label] = {"max_date": None, "lag_business_days": None,
                                 "stale": True, "error": str(exc)}
                any_stale = True
        return {"success": True, "any_stale": any_stale,
                "stale_business_days_threshold": STALE_BUSINESS_DAYS, "tables": tables}
    finally:
        conn.close()


@router.post("/sync/eod")
def sync_eod_gap_fill():
    """
    Gap-fill sector_indices and delivery_data from each table's MAX(date)+1
    through today via the NSE archive fetchers. Weekend dates are skipped;
    dates whose archive file isn't published yet (today before ~18:00 IST,
    holidays) upsert 0 rows and are retried on the next press.
    """
    from quant_engine.data.backfill_sector_indices import backfill_date as sector_backfill_date
    from quant_engine.data.backfill_delivery import backfill_date as delivery_backfill_date
    from quant_engine.data.loader import load_all_symbols

    today = date.today()
    results = {}
    conn = connect()
    try:
        jobs = {
            "sector_indices": lambda c, d: sector_backfill_date(c, d),
            "delivery_data":  None,  # bound below once symbols are loaded
        }
        symbols = set(load_all_symbols())
        jobs["delivery_data"] = lambda c, d: delivery_backfill_date(c, d, symbols)

        for table, job in jobs.items():
            try:
                md = _max_date(conn, f"SELECT MAX(date) FROM {table}")
                start = (date.fromisoformat(md) + timedelta(days=1)) if md else today
                capped = False
                if (today - start).days > MAX_GAP_DAYS:
                    start = today - timedelta(days=MAX_GAP_DAYS)
                    capped = True
                rows, days_filled = 0, 0
                d = start
                while d <= today:
                    if d.weekday() < 5:
                        n = job(conn, d)
                        if n:
                            rows += n
                            days_filled += 1
                    d += timedelta(days=1)
                conn.commit()
                results[table] = {"ok": True, "from": str(start), "rows": rows,
                                  "days_filled": days_filled, "gap_capped": capped}
                logger.info("EOD gap-fill %s: %d rows over %d day(s) from %s%s",
                            table, rows, days_filled, start, " (capped)" if capped else "")
            except Exception as exc:  # noqa: BLE001 — report per-table, don't abort the rest
                logger.error("EOD gap-fill %s failed: %s", table, exc)
                results[table] = {"ok": False, "error": str(exc)}
        return {"success": all(r.get("ok") for r in results.values()), "tables": results}
    finally:
        conn.close()


# ── Macro context syncs (moved from routers/scores.py on 2026-12-14 when the
#    scoring engine was retired; behaviour unchanged) ─────────────────────────

@router.post("/sync/vix")
def sync_vix_today():
    """
    Fetch today's India VIX from NSE and upsert into market_regime table.

    Called automatically by the Node.js Force Sync handler so VIX stays
    current without any manual CSV downloads.

    Returns the date and VIX value that was upserted, or an error message
    if NSE is unreachable.
    """
    import time
    from quant_engine.data.nse_fetcher import NSEFetcher
    from quant_engine.data.turso_client import connect

    try:
        fetcher = NSEFetcher()
        time.sleep(1)
        vix_data = fetcher.fetch_vix()

        if not vix_data or not vix_data.get("vix"):
            return {"success": False, "error": "NSE returned no VIX data"}

        vix_value = float(vix_data["vix"])
        today     = str(date.today())

        conn = connect()
        # Must be a column-scoped upsert, never INSERT OR REPLACE: REPLACE
        # deletes the conflicting row and reinserts it, so every other column
        # on that date (fii_net_cash, dii_net_cash, fii_fo_net_long) is reset
        # to NULL. That is what silently wiped the FII flows written moments
        # earlier by the /sync/fii step of the same force-sync pass.
        conn.execute(
            "INSERT INTO market_regime (date, india_vix) VALUES (?, ?) "
            "ON CONFLICT(date) DO UPDATE SET india_vix = excluded.india_vix",
            (today, vix_value),
        )
        conn.commit()
        conn.close()

        logger.info("VIX sync: upserted %s = %.2f", today, vix_value)
        return {"success": True, "date": today, "india_vix": vix_value}

    except Exception as exc:
        logger.error("VIX sync failed: %s", exc)
        return {"success": False, "error": str(exc)}


@router.post("/sync/fii")
def sync_fii_today():
    """
    Sync FII/DII cash flows into market_regime.

    Two steps, because NSE's live endpoint only ever returns the current
    trading day and ignores date params — one missed run used to mean that
    day's flows were lost for good:
      1. NSE live (authoritative) for today.
      2. Mirror gap-fill for any earlier date in the rolling window that has
         no FII value yet. This is what makes the step self-healing after an
         outage, and what keeps it working from GitHub Actions runners, whose
         datacenter IPs NSE intermittently blocks.

    Reports success if either step wrote a row.
    """
    from quant_engine.data.backfill_fii_dii import fetch_recent, fetch_today
    from quant_engine.data.turso_client import connect

    conn = None
    live_rows = filled_rows = 0
    mirror_ok = False
    warnings = []

    try:
        conn = connect()

        try:
            live_rows = fetch_today(conn)
            conn.commit()
            if not live_rows:
                warnings.append("live: NSE returned no FII/DII data (market may be closed)")
        except Exception as exc:            # never let the primary sink the gap-fill
            logger.warning("FII live fetch failed: %s", exc)
            warnings.append(f"live: {exc}")

        try:
            filled_rows = fetch_recent(conn)
            mirror_ok = True
        except Exception as exc:
            logger.warning("FII mirror gap-fill failed: %s", exc)
            warnings.append(f"mirror: {exc}")

        # A clean mirror pass that wrote nothing means the whole rolling window
        # is already stored — that is up-to-date, not a failure.
        if live_rows or filled_rows or mirror_ok:
            return {
                "success": True,
                "rows": live_rows + filled_rows,
                "live_rows": live_rows,
                "gap_filled_rows": filled_rows,
                # A working gap-fill after a failed live call is still a
                # success, but the caller should see why it was needed.
                "warnings": warnings or None,
            }
        return {"success": False, "error": "; ".join(warnings) or "no FII/DII rows written"}

    except Exception as exc:
        logger.error("FII sync failed: %s", exc)
        return {"success": False, "error": str(exc)}
    finally:
        if conn is not None:
            conn.close()
