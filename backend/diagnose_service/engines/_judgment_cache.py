"""
Shared, committed cache for LLM judgment results, keyed by a hash of
(dimension/engine name, prompt version, model name, input content).

Why this exists: backend/scripts/stability_audit.py proved that when a
page's own content is byte-for-byte identical run to run, an LLM
judgment call on that exact same input still comes back with a
different raw output every time — pure model non-determinism, not a
measurement of anything real changing. For dimensions like
evidence_density and topic_relevance, the whole point of re-running a
diagnosis against the same domain is to see whether ITS CONTENT
changed, not to re-roll the same judgment and risk a different score
purely by chance. Caching the final, already-aggregated judgment
result per input means a repeated diagnosis against unchanged content
returns the exact same result every time, with no LLM call at all.

Where it lives: the judgments table (shared.db), one row per
(namespace, cache key) with a unique constraint. Every process and every
restart sees the same judgments, so the same page text gets the same
score everywhere. state/judgments/*.json are no longer read; they are
only the source for backend/scripts/import_local_state.py.

The input hashed into the key must always be the EXTRACTED, visible
page text, never the raw HTML — raw HTML can carry per-fetch noise
(CSP nonces, cache-busting query strings in asset URLs, etc.) that
changes on every single request even though the real visible content
a human or an AI reader would see did not.

No expiry: when the input content genuinely changes, its hash changes,
which is a different cache key — there is nothing stale to expire.
Each caller's prompt has its own version constant, bumped whenever
that prompt's wording changes in a way that could make a previously
cached judgment unrepresentative of the new prompt; that version is
folded into the key (see make_judgment_cache_key) so an old judgment
is never silently served as if it came from the new prompt.
"""

import hashlib
import logging

from shared.db import DatabaseUnavailable
from shared.db.repositories import judgments

logger = logging.getLogger(__name__)


def make_judgment_cache_key(namespace: str, prompt_version: str, model_name: str, input_content: str) -> str:
    """
    Build the cache key: sha256 of namespace + prompt version + model
    name + input content. `namespace` is normally the dimension name
    (e.g. "evidence_density") so two different engines never collide
    even on coincidentally identical input text. `input_content` must
    be the extracted, visible text actually judged — see module
    docstring for why never raw HTML. Bumping `prompt_version`
    whenever a prompt's wording changes automatically invalidates
    every judgment cached under the old wording, since the key itself
    changes.
    """
    raw = f"{namespace}\x1f{prompt_version}\x1f{model_name}\x1f{input_content}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_cached_judgment(namespace: str, cache_key: str) -> dict | None:
    """
    Return the cached judgment result dict for `cache_key` in
    `namespace`, or None on a miss. A database that cannot be reached is
    treated as a miss rather than raised — a judgment cache should never
    block a diagnosis from running (the diagnosis itself needs the
    database for its result and answers 503 when it is down).
    """
    try:
        return judgments.get_judgment(namespace, cache_key)
    except DatabaseUnavailable:
        logger.warning("Judgment cache read skipped: database unavailable (namespace %s)", namespace)
        return None


def save_judgment(namespace: str, cache_key: str, result: dict) -> None:
    """
    Store `result` (the final, already-aggregated judgment — e.g. the
    union of verified evidence items, or a question's majority
    classification) under `cache_key` in `namespace`, stamped with the
    current time.

    An existing entry is never overwritten: the first judgment stored
    for an input is THE judgment for that input. Two processes saving
    the same key at once is safe (unique constraint, first one stays).

    Only ever call this with a real, successfully-aggregated result —
    never cache a failure or an "insufficient data" outcome, so a
    transient problem is retried on the next diagnosis instead of
    being served back forever.

    If the database cannot be reached nothing is written and the
    diagnosis still completes.
    """
    try:
        judgments.add_judgment(namespace, cache_key, result)
    except DatabaseUnavailable:
        logger.warning("Judgment cache write skipped: database unavailable (namespace %s)", namespace)
