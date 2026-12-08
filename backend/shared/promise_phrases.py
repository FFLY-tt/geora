"""
The words we never use because they promise what we cannot promise. The list lives in promise_phrases.json, the one place for it:
the page text tests of the front end read the "ui" part, and the check of a draft uses the "draft" part here.
"""

import json
import re
from pathlib import Path

_DATA = json.loads((Path(__file__).with_name("promise_phrases.json")).read_text(encoding="utf-8"))
UI_PATTERNS: list[str] = list(_DATA["ui"])
DRAFT_PATTERNS: list[str] = list(_DATA["draft"])
PROMPT_TEXT: str = _DATA["prompt_text"]
# "ui" is for our own words and is matched on whole words. "draft" is for customer drafts and each pattern has its own boundaries.
UI_PATTERN = re.compile(r"\b(" + "|".join(UI_PATTERNS) + r")\b", re.IGNORECASE)
_PATTERN = re.compile("|".join(f"(?:{p})" for p in DRAFT_PATTERNS), re.IGNORECASE)

REASON = "This is a promise we cannot keep. Take it out or say what we measured."


def find_in(text: str) -> list[dict]:
    """One entry for each line of the text that holds a promise: the words of the line around it, shaped like an unsupported claim."""
    found, seen = [], set()
    for line in (text or "").splitlines():
        match = _PATTERN.search(line)
        if not match:
            continue
        quote = " ".join(line.split())[:300]
        if quote in seen:
            continue
        seen.add(quote)
        found.append({"claim": f"Promise: {" ".join(match.group(0).lower().split())}", "quote": quote, "verdict": "promise", "reason": REASON})
    return found
