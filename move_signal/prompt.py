"""The M1 prompt, its output schema, and the hash that keys the cache.

Any change to the template, the schema or the input settings changes
PROMPT_HASH, so old answers are never mixed with new ones.

The schema asks for the evidence first and the rating last. A model without a
thinking step writes fields in order, so the rating is then conditioned on the
quote and reason it has just written.
"""
from __future__ import annotations

import hashlib
import json

from move_signal import config

MATERIALITY = ("high", "medium", "low")
DIRECTION = ("up", "down", "unclear")

TEMPLATE = """You screen Indian stock-exchange filings for one question: could this filing, on its own, move the company's share price much more than usual in the next trading session?

Rate "materiality":
- high: likely to move the price well beyond a normal day. Examples: quarterly or annual financial results; large orders or contracts; mergers, acquisitions, demergers or stake sales; fund raising; credit rating changes; resignation or removal of the CEO, MD, CFO or auditor; regulatory penalties or orders; defaults, fraud or insolvency; plant shutdowns or major accidents.
- medium: relevant news that could move the price somewhat. Examples: small orders; appointments or exits below CEO and CFO level; dividends, buybacks or splits of a usual size; capacity or product updates; guidance or business updates.
- low: procedural or routine. Examples: notices of meetings or calls, compliance certificates, newspaper notices, trading-window closures, share transfers, ESOP allotments, minor clarifications.

"direction": "up" if the news is good for the share price, "down" if bad, "unclear" if mixed or impossible to tell.
"reason": why, in 20 words or fewer.
"evidence_quote": the phrase from the filing that most supports your rating, copied exactly, 30 words or fewer.

Company: <<COMPANY>>
Category: <<CATEGORY>>
Headline: <<HEADLINE>>

Filing text (first pages; may be empty):
<<DOCUMENT>>"""

RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "evidence_quote": {"type": "STRING"},
        "reason": {"type": "STRING"},
        "materiality": {"type": "STRING", "enum": list(MATERIALITY)},
        "direction": {"type": "STRING", "enum": list(DIRECTION)},
    },
    "required": ["evidence_quote", "reason", "materiality", "direction"],
    "propertyOrdering": ["evidence_quote", "reason", "materiality", "direction"],
}


def compute_hash(template: str = TEMPLATE, schema: dict = RESPONSE_SCHEMA,
                 max_doc_chars: int = config.MAX_DOC_CHARS,
                 temperature: float = config.TEMPERATURE) -> str:
    blob = json.dumps({"template": template, "schema": schema,
                       "max_doc_chars": max_doc_chars, "temperature": temperature},
                      sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


PROMPT_HASH = compute_hash()


def render(company: str, category: str, headline: str, document: str) -> str:
    """Fill the template. Plain replacement, so braces in a filing are harmless."""
    return (TEMPLATE
            .replace("<<COMPANY>>", company or "")
            .replace("<<CATEGORY>>", category or "")
            .replace("<<HEADLINE>>", headline or "")
            .replace("<<DOCUMENT>>", document or ""))
