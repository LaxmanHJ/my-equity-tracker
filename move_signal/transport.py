"""One Gemini call that returns structured JSON — M1's transport.

This mirrors CATALAN's Gemini transport (catalan/scoring/scorer.py,
``_gemini_generate``) and reuses its error types. It needs its own function for
two reasons:
  - structured output: the request carries a response schema, so the answer is
    a JSON object with fixed fields rather than free text;
  - its own key (MOVE_SIGNAL_GEMINI_API_KEY), so M1 never spends CATALAN's
    free daily quota.

Checks kept from CATALAN: the served model must equal the one requested, no
thinking tokens, a per-day 429 stops the run, and per-minute 429s, network
errors and 5xx answers are retried a few times.
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, Optional

from catalan.scoring.scorer import GEMINI_URL, ModelDrift, ModelGone, QuotaExhausted
from move_signal import config

__all__ = ["Reply", "Transient", "generate_json", "ModelDrift", "ModelGone", "QuotaExhausted"]

REFUSALS = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"}


class Transient(RuntimeError):
    """Worth retrying; if it persists the filing stays unscored for the next run."""

    def __init__(self, message: str, wait: float = 5.0):
        super().__init__(message)
        self.wait = wait


@dataclass
class Reply:
    data: Optional[dict]        # the parsed JSON object, or None when unusable
    raw: str                    # the answer text as returned
    input_tokens: int
    output_tokens: int
    note: Optional[str] = None  # e.g. "prompt blocked: SAFETY"


_lock = threading.Lock()
_last_call = [0.0]


def _retry_delay(err: Dict) -> float:
    for d in err.get("details") or []:
        delay = d.get("retryDelay")
        if isinstance(delay, str) and delay.endswith("s"):
            try:
                return float(delay[:-1])
            except ValueError:
                pass
    return 30.0


def _request_body(prompt: str, schema: dict) -> dict:
    return {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": config.TEMPERATURE,
            "maxOutputTokens": config.MAX_OUTPUT_TOKENS,
            "responseMimeType": "application/json",
            "responseSchema": schema,
        },
    }


def _once(prompt: str, schema: dict, model_id: str, key: str, post: Callable,
          sleep: Callable, min_interval: float) -> Reply:
    import requests

    with _lock:                                   # one request at a time, spaced
        wait = _last_call[0] + min_interval - time.monotonic()
        if wait > 0:
            sleep(wait)
        try:
            r = post(GEMINI_URL.format(model=model_id), headers={"x-goog-api-key": key},
                     json=_request_body(prompt, schema), timeout=config.TIMEOUT_SECONDS)
        except requests.RequestException as exc:
            raise Transient(f"{type(exc).__name__}: {exc}") from exc
        finally:
            _last_call[0] = time.monotonic()

    if r.status_code == 429:
        try:
            err = (r.json() if r.content else {}).get("error", {})
        except ValueError:
            err = {}
        if "PerDay" in r.text:
            raise QuotaExhausted(err.get("message", "daily quota exhausted")[:200])
        raise Transient("per-minute rate limit", wait=_retry_delay(err))
    if r.status_code == 404 and ("not found" in r.text.lower() or model_id in r.text):
        raise ModelGone(f"HTTP 404 for {model_id}: {r.text[:160]}")
    if r.status_code >= 500:
        raise Transient(f"HTTP {r.status_code}")
    if not r.ok:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")

    try:
        j = r.json()
    except ValueError as exc:
        raise Transient(f"non-JSON body (HTTP {r.status_code})") from exc

    usage = j.get("usageMetadata") or {}
    tokens_in = int(usage.get("promptTokenCount") or 0)
    tokens_out = int(usage.get("candidatesTokenCount") or 0)
    candidates = j.get("candidates") or []
    if not candidates:
        reason = (j.get("promptFeedback") or {}).get("blockReason")
        if not reason:
            raise Transient("no candidates and no blockReason")
        return Reply(None, "", tokens_in, tokens_out, note=f"prompt blocked: {reason}")
    served = j.get("modelVersion")
    if served != model_id:
        raise ModelDrift(f"requested {model_id!r}, Google served {served!r}")
    if int(usage.get("thoughtsTokenCount") or 0) > 0:
        raise ModelDrift(f"{model_id} produced thinking tokens; it is expected to use none")

    cand = candidates[0]
    finish = cand.get("finishReason")
    text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", [])
                   if not p.get("thought")).strip()
    if not text:
        if finish in REFUSALS:
            return Reply(None, "", tokens_in, tokens_out, note=f"empty answer: {finish}")
        raise Transient(f"empty answer, finishReason={finish}")
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    note = "cut_off_at_token_limit" if finish == "MAX_TOKENS" else None
    return Reply(data if isinstance(data, dict) else None, text, tokens_in, tokens_out, note=note)


def generate_json(prompt: str, schema: dict, *, model_id: str = config.MODEL_ID,
                  api_key: Optional[str] = None, post: Optional[Callable] = None,
                  sleep: Callable = time.sleep,
                  min_interval: float = config.MIN_INTERVAL_SECONDS) -> Reply:
    """Ask once (with retries for transient failures) and return the reply."""
    key = api_key or os.getenv(config.API_KEY_ENV)
    if not key:
        raise RuntimeError(f"{config.API_KEY_ENV} is not set. Add it to the repo .env; "
                           "move_signal deliberately does not use CATALAN's GEMINI_API_KEY.")
    if post is None:
        import requests
        post = requests.post
    for attempt in range(config.MAX_RETRIES + 1):
        try:
            return _once(prompt, schema, model_id, key, post, sleep, min_interval)
        except Transient as exc:
            if attempt == config.MAX_RETRIES:
                raise
            sleep(min(exc.wait, 60.0))
    raise AssertionError("unreachable")  # pragma: no cover
