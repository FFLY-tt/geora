"""
The words we never use because they promise what we cannot promise. The list lives in promise_phrases.json, the one place for it:
the page text tests of the front end read the same file, and the check of a draft uses it here.
"""

import json
import re
from pathlib import Path

_DATA = json.loads((Path(__file__).with_name("promise_phrases.json")).read_text(encoding="utf-8"))
PATTERNS: list[str] = list(_DATA["patterns"])
PROMPT_TEXT: str = _DATA["prompt_text"]
_PATTERN = re.compile(r"\b(" + "|".join(PATTERNS) + r")\b", re.IGNORECASE)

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
        found.append({"claim": f"Promise: {match.group(0).lower()}", "quote": quote, "verdict": "promise", "reason": REASON})
    return found
