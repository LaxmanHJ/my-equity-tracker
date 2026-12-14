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

VERSION = "v2"
# Earlier prompts, by hash, so stored results stay labelled after a change.
HISTORY = {"47d16bc152087cd5": "v1"}

# v2 (2026-12-14), after the first live run: a routine step in an event
# announced before is low; debt raising is low and equity raising high;
# appointments are medium at most; an empty filing with a bare category
# headline is medium/unclear. See wiki/concepts/move_signal.md.
TEMPLATE = """You screen Indian stock-exchange filings for one question: could this filing, on its own, move the company's share price much more than usual in the next trading session? Judge the new information in this filing, not the size of an event it only refers to.

Rate "materiality":
- high: likely to move the price well beyond a normal day. Examples: quarterly or annual financial results; large orders or contracts; mergers, acquisitions, demergers or stake sales; raising equity (QIP, preferential issue, rights issue, offer for sale); credit rating upgrades or downgrades; resignation or removal of the CEO, MD, CFO or auditor; regulatory penalties or orders; defaults, fraud or insolvency; plant shutdowns or major accidents.
- medium: relevant news that could move the price somewhat. Examples: small orders; appointments at any level, including CEO, MD, CFO or directors; exits below CEO and CFO level; dividends, buybacks or splits of a usual size; capacity or product updates; guidance or business updates.
- low: procedural or routine. Examples: notices of meetings or calls, compliance certificates, newspaper notices, trading-window closures, share transfers, ESOP allotments, minor clarifications; raising or repaying debt (NCDs, bonds, commercial paper) unless it signals financial stress; and any routine step in an event announced before, such as a notice of a shareholder or creditor meeting, voting or postal-ballot results, a record, effective or court hearing date, the closure of a buyback, a reaffirmed credit rating, or a schedule of investor or analyst meetings.

If the filing text is empty and the headline names only a category without saying what happened, rate "medium" with direction "unclear".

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
