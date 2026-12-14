"""M1 — a size score for each exchange filing.

For every filing in scope it asks one cheap model call: could this filing, on
its own, move the price much more than usual? The answer is stored with the
evidence quote and reason, so every rating can be checked by eye.

Scope: your holdings (src/config/portfolio.js), move_signal/watchlist.json and
the NIFTY 500 (CATALAN's frozen 2026-10-18 list). Filings come from CATALAN's
local store, read-only, after CATALAN's own exclusions and near-duplicate
filter, then this module's procedural skip list (config.SKIP_CATEGORIES).

Dry run is the default. It prints what would be scored and the estimated
cost, and writes nothing.

    python3 -m move_signal.materiality                              # dry run, last 3 days
    python3 -m move_signal.materiality --since 2026-12-08 --until 2026-12-12 --limit 200
    python3 -m move_signal.materiality --since 2026-12-08 --limit 200 --live
    python3 -m move_signal.materiality --report --since 2026-12-08
    python3 -m move_signal.materiality --review 50 --since 2026-12-08   # CSV for a hand check
    python3 -m move_signal.materiality --recheck                        # re-run quote checks, no model calls
"""
from __future__ import annotations

import argparse
import csv
import difflib
import json
import random
import re
import sqlite3
import uuid
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from move_signal import config, store
from move_signal import prompt as P

IST = ZoneInfo("Asia/Kolkata")


# ── Scope ────────────────────────────────────────────────────────────────────

def holdings(path: Path = config.PORTFOLIO_JS) -> List[str]:
    """NSE symbols of the portfolio, from the Node config's displaySymbol fields."""
    text = Path(path).read_text(encoding="utf-8")
    return sorted(set(re.findall(r"displaySymbol:\s*['\"]([A-Z0-9&_-]+)['\"]", text)))


def watchlist(path: Path = config.WATCHLIST_PATH) -> List[str]:
    p = Path(path)
    if not p.exists():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    symbols = data.get("symbols", []) if isinstance(data, dict) else data
    return sorted({str(s).strip().upper() for s in symbols if str(s).strip()})


def _study_universe() -> Iterable[str]:
    from catalan.data.universe import study_universe
    return study_universe()


def scope(include_universe: bool = True, hold: Optional[Iterable[str]] = None,
          watch: Optional[Iterable[str]] = None,
          universe: Optional[Iterable[str]] = None) -> Dict[str, Tuple[str, ...]]:
    """symbol -> why it is in scope (holding / watchlist / nifty500)."""
    tags: Dict[str, List[str]] = {}
    for s in (holdings() if hold is None else hold):
        tags.setdefault(s, []).append("holding")
    for s in (watchlist() if watch is None else watch):
        tags.setdefault(s, []).append("watchlist")
    if include_universe:
        for s in (_study_universe() if universe is None else universe):
            tags.setdefault(s, []).append("nifty500")
    return {s: tuple(v) for s, v in tags.items()}


# ── Selection ────────────────────────────────────────────────────────────────

SELECT_SQL = """
SELECT a.id, a.symbol, a.seq_id, a.company, a.announced_at, a.headline, a.category,
       a.attachment_size, a.attachment_url, p.status AS pdf_status, p.text AS pdf_text
FROM announcements a
LEFT JOIN pdf_texts p ON p.announcement_id = a.id
WHERE a.announced_at >= ? AND a.announced_at < ?
"""


def catalan_readonly(path: Optional[Path] = None) -> sqlite3.Connection:
    """CATALAN's local store, opened read-only at the SQLite level."""
    from catalan.config import DB_PATH
    p = Path(path or DB_PATH)
    if not p.exists():
        raise FileNotFoundError(f"{p} not found. Build it with: python3 -m catalan.data.archive --rebuild")
    conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def candidates(cat_conn: sqlite3.Connection, since: date, until: date,
               scope_map: Dict[str, Tuple[str, ...]]) -> Tuple[List[Dict], Dict[str, int]]:
    """Filings in [since, until] for symbols in scope, filtered, newest first."""
    from catalan.scoring import filters

    rows = [dict(r) for r in cat_conn.execute(
        SELECT_SQL, (since.isoformat(), (until + timedelta(days=1)).isoformat()))]
    in_scope = [r for r in rows if r["symbol"] in scope_map]
    kept, counts = filters.apply_all(in_scope)       # whole symbol-days, so no context needed
    procedural = [r for r in kept if r.get("category") in config.SKIP_CATEGORIES]
    kept = [r for r in kept if r.get("category") not in config.SKIP_CATEGORIES]
    for r in kept:
        r["scope"] = scope_map[r["symbol"]]
        r["input_kind"] = "pdf" if (r.get("pdf_status") == "ok" and r.get("pdf_text")) else "headline"
    kept.sort(key=lambda r: (r["announced_at"], r["id"]), reverse=True)
    counts = {"in_window": len(rows), "in_scope": len(in_scope),
              "excluded_category": counts["excluded_category"],
              "excluded_headline": counts["excluded_headline"],
              "excluded_duplicate": counts["excluded_duplicate"],
              "skipped_procedural": len(procedural), "selected": len(kept)}
    return kept, counts


# ── One filing ───────────────────────────────────────────────────────────────

def build_prompt(row: Dict) -> Tuple[str, str]:
    """(prompt text, source text the evidence quote must come from)."""
    document = (row.get("pdf_text") or "")[: config.MAX_DOC_CHARS] if row.get("input_kind") == "pdf" else ""
    text = P.render(company=row.get("company") or row["symbol"], category=row.get("category") or "",
                    headline=row.get("headline") or "", document=document)
    return text, f"{row.get('headline') or ''}\n{document}"


_NON_ALNUM = re.compile(r"[\W_]+")
_ELLIPSIS = re.compile(r"\.\s*\.\s*\.|…")
QUOTE_FLAGS = ("no_quote", "quote_edited", "quote_not_in_text")


def _alnum(text: Optional[str]) -> str:
    """Letters and digits only, lower case. Forgives spacing, punctuation, curly
    quotes and PDF-extraction glitches such as 'from76.6' or 't:o'."""
    return _NON_ALNUM.sub("", (text or "").lower())


def _mostly_copied(frag: str, src: str) -> bool:
    """At least 80% of frag copied, in order, from one stretch of src."""
    m = difflib.SequenceMatcher(None, frag, src, autojunk=False).find_longest_match(0, len(frag), 0, len(src))
    start = max(0, m.b - m.a - len(frag))
    window = src[start: start + 3 * len(frag) + 40]
    blocks = difflib.SequenceMatcher(None, frag, window, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks if b.size >= 4) >= 0.8 * len(frag)


def quote_check(quote: Optional[str], source: str) -> Optional[str]:
    """None when the quote is in the text, allowing '...' to mark skipped words;
    'quote_edited' when a part is mostly copied but altered (a dropped bracket,
    a reworded word, parts out of order); 'quote_not_in_text' when a part can't
    be found."""
    frags = [f for f in (_alnum(x) for x in _ELLIPSIS.split(quote or "")) if len(f) >= 3]
    if not frags:
        return "no_quote"
    src = _alnum(source)
    pos, edited = 0, False
    for f in frags:
        i = src.find(f, pos)
        if i >= 0:
            pos = i + len(f)
        elif _mostly_copied(f, src):
            edited = True
        else:
            return "quote_not_in_text"
    return "quote_edited" if edited else None


def check_answer(data: Optional[dict], source: str) -> Tuple[Dict, List[str]]:
    """Normalise the model's answer and list anything wrong with it."""
    fields = {k: None for k in ("materiality", "direction", "reason", "evidence_quote")}
    if not isinstance(data, dict):
        return fields, ["unparseable"]
    for k in fields:
        v = data.get(k)
        fields[k] = v.strip() if isinstance(v, str) else None
    checks: List[str] = []
    if fields["materiality"] not in P.MATERIALITY:
        checks.append("bad_materiality")
        fields["materiality"] = None
    if fields["direction"] not in P.DIRECTION:
        checks.append("bad_direction")
        fields["direction"] = None
    if fields["reason"] and len(fields["reason"].split()) > 20:
        checks.append("reason_over_20_words")
    flag = quote_check(fields["evidence_quote"], source)
    if flag:
        checks.append(flag)
    return fields, checks


def estimate_tokens(text: str) -> int:
    # Calibrated on the first live run: 3.3 characters per token (filings are
    # dense with numbers and names), where 4 under-estimated by about 20%.
    return max(1, round(len(text) / 3.3))


def cost_usd(tokens_in: int, tokens_out: int) -> float:
    return tokens_in * config.PRICE_IN_PER_M / 1e6 + tokens_out * config.PRICE_OUT_PER_M / 1e6


# ── A run ────────────────────────────────────────────────────────────────────

def run(since: date, until: date, *, live: bool = False, limit: Optional[int] = None,
        include_universe: bool = True, cat_conn: Optional[sqlite3.Connection] = None,
        ms_conn: Optional[sqlite3.Connection] = None,
        scope_map: Optional[Dict[str, Tuple[str, ...]]] = None,
        generate: Optional[Callable] = None, now: Optional[datetime] = None,
        out: Callable[[str], None] = print) -> Dict:
    now = now or datetime.now(IST)
    scope_map = scope(include_universe) if scope_map is None else scope_map
    cat_conn = cat_conn or catalan_readonly()
    if ms_conn is None:
        ms_conn = store.connect(create=live)          # a dry run never creates the file

    rows, counts = candidates(cat_conn, since, until, scope_map)
    done = store.scored_keys(ms_conn, P.PROMPT_HASH, config.MODEL_ID)
    todo = [r for r in rows if (r["symbol"], r["seq_id"]) not in done]
    room = max(0, config.DAILY_CALL_CAP - store.calls_on(ms_conn, now.date().isoformat()))
    n = min(len(todo), room if limit is None else min(limit, room))
    batch = todo[:n]

    est_in = sum(estimate_tokens(build_prompt(r)[0]) for r in batch)
    est_out = n * config.EST_OUTPUT_TOKENS
    by_kind = Counter(r["input_kind"] for r in batch)
    by_scope = Counter(tag for r in batch for tag in r["scope"])
    out(f"move_signal M1 — {since} to {until} — model {config.MODEL_ID}, prompt {P.PROMPT_HASH}")
    out(f"  filings in window {counts['in_window']}, in scope {counts['in_scope']}; "
        f"excluded: category {counts['excluded_category']}, headline {counts['excluded_headline']}, "
        f"duplicate {counts['excluded_duplicate']}, procedural {counts['skipped_procedural']}")
    out(f"  selected {counts['selected']}, already scored {counts['selected'] - len(todo)}, "
        f"daily room {room} of {config.DAILY_CALL_CAP} -> {'scoring' if live else 'would score'} {n}")
    out(f"  input: {by_kind.get('pdf', 0)} with PDF text, {by_kind.get('headline', 0)} headline only; "
        f"scope: {dict(by_scope)}")
    out(f"  estimated tokens in {est_in:,}, out {est_out:,} -> ${cost_usd(est_in, est_out):.4f} at list price")

    summary = {"dry_run": not live, "selected": counts["selected"], "todo": len(todo),
               "batch": n, "estimated_cost_usd": cost_usd(est_in, est_out), "counts": counts}
    if not live:
        out("  dry run: nothing called, nothing written. Add --live to score.")
        return summary
    if n == 0:
        return {**summary, "called": 0, "stored": 0}

    from move_signal import transport
    generate = generate or transport.generate_json
    _label_prompts(ms_conn)
    run_id = f"{now:%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    started = now.isoformat(timespec="seconds")
    called = stored = failed = tok_in = tok_out = 0
    stop_reason = None
    checks_seen: Counter = Counter()
    finished = False
    try:
        for r in batch:
            text, source = build_prompt(r)
            try:
                reply = generate(text, P.RESPONSE_SCHEMA)
            except transport.QuotaExhausted as exc:
                stop_reason = f"daily quota: {exc}"
                break
            except transport.ModelDrift as exc:           # includes ModelGone
                stop_reason = f"model check failed: {exc}"
                break
            except transport.Transient as exc:
                called += 1
                failed += 1                              # left unscored for the next run
                out(f"  ! {r['symbol']} {r['seq_id']}: {exc}")
                continue
            except RuntimeError as exc:                  # bad key, invalid request: stop, don't burn calls
                stop_reason = f"error: {exc}"
                break
            called += 1
            fields, checks = check_answer(reply.data, source)
            if reply.note:
                checks.append(reply.note)
            checks_seen.update(checks)
            tok_in += reply.input_tokens
            tok_out += reply.output_tokens
            store.save_result(ms_conn, {
                "symbol": r["symbol"], "seq_id": r["seq_id"], "prompt_hash": P.PROMPT_HASH,
                "model_id": config.MODEL_ID, "announced_at": r["announced_at"], "category": r.get("category"),
                "scope": r["scope"], "input_kind": r["input_kind"], **fields, "checks": checks,
                "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens,
                "cost_usd": cost_usd(reply.input_tokens, reply.output_tokens), "run_id": run_id,
                "scored_at_ist": datetime.now(IST).isoformat(timespec="seconds"),
                "company": r.get("company"), "headline": r.get("headline"),
                "attachment_url": r.get("attachment_url")})
            stored += 1
        finished = True
    finally:
        # Always record the run, even after Ctrl-C or a crash: the daily call
        # cap counts calls from this table.
        if not finished and stop_reason is None:
            stop_reason = "interrupted"
        total = cost_usd(tok_in, tok_out)
        store.save_run(ms_conn, {
            "run_id": run_id, "started_at_ist": started,
            "finished_at_ist": datetime.now(IST).isoformat(timespec="seconds"),
            "model_id": config.MODEL_ID, "prompt_hash": P.PROMPT_HASH, "selected": counts["selected"],
            "called": called, "stored": stored, "failed": failed, "input_tokens": tok_in,
            "output_tokens": tok_out, "cost_usd": total, "stop_reason": stop_reason})
    out(f"  run {run_id}: called {called}, stored {stored}, failed {failed}"
        + (f", stopped: {stop_reason}" if stop_reason else ""))
    out(f"  tokens in {tok_in:,}, out {tok_out:,} -> ${total:.4f} at list price"
        + (f" (${100 * total / stored:.4f} per 100 filings)" if stored else ""))
    if checks_seen:
        out(f"  checks: {dict(checks_seen)}")
    return {**summary, "run_id": run_id, "called": called, "stored": stored, "failed": failed,
            "cost_usd": total, "stop_reason": stop_reason}


# ── Reading results back ─────────────────────────────────────────────────────

def _scored(ms_conn: sqlite3.Connection, since: date, until: date) -> List[Dict]:
    return [dict(r) for r in ms_conn.execute(
        "SELECT * FROM materiality WHERE prompt_hash = ? AND model_id = ? "
        "AND announced_at >= ? AND announced_at < ? ORDER BY announced_at DESC",
        (P.PROMPT_HASH, config.MODEL_ID, since.isoformat(), (until + timedelta(days=1)).isoformat()))]


def report(since: date, until: date, ms_conn: Optional[sqlite3.Connection] = None,
           out: Callable[[str], None] = print) -> Dict:
    """Ratings by category, the share of failed checks, and cost per 100 filings."""
    ms_conn = ms_conn or store.connect(create=False)
    rows = _scored(ms_conn, since, until) if ms_conn else []
    if not rows:
        out("No scored filings in that window.")
        return {"n": 0}
    by_cat: Dict[str, Counter] = {}
    for r in rows:
        by_cat.setdefault(r["category"] or "(none)", Counter())[r["materiality"] or "unusable"] += 1
    out(f"{len(rows)} scored filings, {since} to {until}, prompt {P.PROMPT_HASH}")
    out(f"{'category':58s} {'high':>5s} {'med':>5s} {'low':>5s} {'n/a':>5s}")
    for cat, c in sorted(by_cat.items(), key=lambda kv: -sum(kv[1].values())):
        out(f"{cat[:58]:58s} {c['high']:5d} {c['medium']:5d} {c['low']:5d} {c['unusable']:5d}")
    checks = Counter(ch for r in rows for ch in json.loads(r["checks"]))
    total = sum(r["cost_usd"] or 0 for r in rows)
    out(f"direction: {dict(Counter(r['direction'] for r in rows))}")
    out(f"failed checks: {dict(checks) or 'none'}")
    out(f"cost ${total:.4f} at list price, ${100 * total / len(rows):.4f} per 100 filings")
    return {"n": len(rows), "by_category": by_cat, "checks": checks, "cost_usd": total}


def _label_prompts(ms_conn: sqlite3.Connection) -> None:
    store.label_prompt(ms_conn, P.PROMPT_HASH, P.VERSION)
    for prompt_hash, version in P.HISTORY.items():
        store.label_prompt(ms_conn, prompt_hash, version)


def recheck(ms_conn: Optional[sqlite3.Connection] = None, cat_conn: Optional[sqlite3.Connection] = None,
            out: Callable[[str], None] = print) -> Dict[str, Counter]:
    """Re-run the quote check on stored results with the current checker, and
    fill in filing details (company, headline, link) that older rows lack.
    No model calls. Other checks are kept as they were."""
    ms_conn = ms_conn or store.connect(create=False)
    if ms_conn is None:
        out("Nothing stored yet.")
        return {"before": Counter(), "after": Counter()}
    cat_conn = cat_conn or catalan_readonly()
    _label_prompts(ms_conn)
    before: Counter = Counter()
    after: Counter = Counter()
    filled = 0
    for r in list(ms_conn.execute("SELECT * FROM materiality")):
        old = json.loads(r["checks"])
        a = cat_conn.execute(
            "SELECT a.symbol, a.company, a.headline, a.category, a.attachment_url, "
            "p.status AS pdf_status, p.text AS pdf_text "
            "FROM announcements a LEFT JOIN pdf_texts p ON p.announcement_id = a.id "
            "WHERE a.symbol = ? AND a.seq_id = ?", (r["symbol"], r["seq_id"])).fetchone()
        if a is not None and r["headline"] is None:
            ms_conn.execute("UPDATE materiality SET company = ?, headline = ?, attachment_url = ? "
                            "WHERE symbol = ? AND seq_id = ? AND prompt_hash = ? AND model_id = ?",
                            (a["company"], a["headline"], a["attachment_url"],
                             r["symbol"], r["seq_id"], r["prompt_hash"], r["model_id"]))
            filled += 1
        if "unparseable" in old or a is None:
            new = old
        else:
            _, source = build_prompt({**dict(a), "input_kind": r["input_kind"]})
            flag = quote_check(r["evidence_quote"], source)
            new = [c for c in old if c not in QUOTE_FLAGS] + ([flag] if flag else [])
        before.update(old)
        after.update(new)
        if new != old:
            ms_conn.execute("UPDATE materiality SET checks = ? WHERE symbol = ? AND seq_id = ? "
                            "AND prompt_hash = ? AND model_id = ?",
                            (json.dumps(new), r["symbol"], r["seq_id"], r["prompt_hash"], r["model_id"]))
    ms_conn.commit()
    out(f"checks before: {dict(before) or 'none'}")
    out(f"checks after:  {dict(after) or 'none'}")
    if filled:
        out(f"filled in company, headline and link for {filled} older results")
    return {"before": before, "after": after, "filled": filled}


def review_sample(since: date, until: date, n: int = 50, seed: int = 7,
                  ms_conn: Optional[sqlite3.Connection] = None,
                  cat_conn: Optional[sqlite3.Connection] = None,
                  path: Optional[Path] = None) -> Path:
    """Write a random sample to CSV for a hand check, with a blank column for your rating."""
    ms_conn = ms_conn or store.connect(create=False)
    rows = _scored(ms_conn, since, until) if ms_conn else []
    if not rows:
        raise SystemExit("No scored filings in that window.")
    sample = random.Random(seed).sample(rows, min(n, len(rows)))
    cat_conn = cat_conn or catalan_readonly()
    headlines = {(r["symbol"], r["seq_id"]): r["headline"] for r in cat_conn.execute(
        "SELECT symbol, seq_id, headline FROM announcements WHERE announced_at >= ? AND announced_at < ?",
        (since.isoformat(), (until + timedelta(days=1)).isoformat()))}
    path = path or config.REVIEW_DIR / f"review_{since}_{until}_n{len(sample)}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["announced_at", "symbol", "category", "headline", "input_kind", "materiality",
                    "direction", "reason", "evidence_quote", "checks", "your_materiality", "your_note"])
        for r in sorted(sample, key=lambda r: r["announced_at"]):
            w.writerow([r["announced_at"], r["symbol"], r["category"],
                        headlines.get((r["symbol"], r["seq_id"]), ""), r["input_kind"], r["materiality"],
                        r["direction"], r["reason"], r["evidence_quote"], r["checks"], "", ""])
    return path


# ── CLI ──────────────────────────────────────────────────────────────────────

def _day(s: str) -> date:
    return date.fromisoformat(s)


def main(argv: Optional[Sequence[str]] = None) -> None:
    today = datetime.now(IST).date()
    ap = argparse.ArgumentParser(description="M1: size score for each exchange filing (dry run by default)")
    ap.add_argument("--since", type=_day, default=today - timedelta(days=2), help="first IST day (default: 2 days ago)")
    ap.add_argument("--until", type=_day, default=today, help="last IST day (default: today)")
    ap.add_argument("--limit", type=int, help="score at most this many (newest first)")
    ap.add_argument("--live", action="store_true", help="call the model and store results")
    ap.add_argument("--dry-run", action="store_true", help="the default; listed for clarity")
    ap.add_argument("--no-universe", action="store_true", help="holdings and watchlist only")
    ap.add_argument("--report", action="store_true", help="summarise stored results")
    ap.add_argument("--review", type=int, metavar="N", help="write N random results to a CSV for a hand check")
    ap.add_argument("--recheck", action="store_true",
                    help="re-run quote checks and fill in missing filing details (no model calls)")
    args = ap.parse_args(argv)
    if args.recheck:
        recheck()
    elif args.report:
        report(args.since, args.until)
    elif args.review:
        print(review_sample(args.since, args.until, n=args.review))
    else:
        run(args.since, args.until, live=args.live and not args.dry_run, limit=args.limit,
            include_universe=not args.no_universe)


if __name__ == "__main__":
    main()
