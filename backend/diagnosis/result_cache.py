"""
Database cache for full diagnosis results, keyed by domain.

Individual engine calls have residual run-to-run variance even after
freezing the buyer questions (see engines/_question_sets.py and the
citation_visibility/topic_relevance investigation) — Perplexity's own
answer generation is not deterministic even for an identical query.
Rather than chasing that at the engine level, this cache makes the whole
/api/diagnose response itself stable for a fixed window (FREE_RESULT_TTL_DAYS, 7 days) per
domain: a repeated check against the same domain within that window
always returns the exact same result, computed once. There is
deliberately no way to force a recompute from the request — see
server.py's diagnose route.

A fresh result is only reused for the answer engine, the method version of asking it and the question set version that made it, so a change in how an
engine is asked never returns an old result. The answers of two engines are never mixed, neither as a fresh result nor as
the "previous result" of a comparison.

Results live in the diagnosis_results table (shared.db). Every process
sees the same rows and they survive a restart. A row is never changed
or deleted when it expires: it stops being served as a fresh result
(expires_at is compared with the clock at read time) but stays as "the
previous result" for the before/after comparison. If the database
cannot be reached these functions raise shared.db.DatabaseUnavailable
and the API answers 503.
"""

import uuid
from datetime import timedelta

from diagnosis.engines._question_sets import get_company_assignment, get_current_question_set
from shared.config import ANSWER_ENGINE_METHODS, settings
from shared.db.repositories import results


def cache_ttl() -> timedelta:
    """How long a stored result is returned again for the same domain: FREE_RESULT_TTL_DAYS days (docs/08, 3.6)."""
    return timedelta(days=max(1, settings.free_result_ttl_days))


# Dimensions that are no longer part of the free diagnosis (decision D18). Results stored before that still carry
# them. They are left out when a stored result is read, so the response has the same shape as a new one.
RETIRED_DIMENSIONS = ("fact_consistency",)


def _without_retired(entry: dict | None) -> dict | None:
    """`entry` without the retired dimensions, and without their method versions and page lists in the provenance."""
    if entry is None:
        return None
    cleaned = dict(entry)
    cleaned["dimensions"] = [
        dim for dim in entry.get("dimensions") or []
        if not (isinstance(dim, dict) and dim.get("dimension") in RETIRED_DIMENSIONS)
    ]
    provenance = entry.get("provenance")
    if isinstance(provenance, dict):
        cleaned["provenance"] = {
            key: ({k: v for k, v in value.items() if k not in RETIRED_DIMENSIONS} if isinstance(value, dict) else value)
            for key, value in provenance.items()
        }
    return cleaned


def _made_with_current_questions(domain: str, entry: dict) -> bool:
    """
    False when the company is sorted into a category whose approved question set is not the one this result was made with.
    The result is then not served: a new set is a new yardstick (docs/08, 3.6). A result with no recorded question set, or a
    company with no category yet, is served as before.
    """
    used = (entry.get("provenance") or {}).get("question_set")
    assignment = get_company_assignment(domain)
    if not used or not assignment:
        return True
    current = get_current_question_set(assignment["category_id"])
    if current is None:
        return True
    return used.get("category_id") == current["category_id"] and used.get("version") == current["version"]


def get_cached_result(domain: str) -> dict | None:
    """
    Return the stored diagnosis entry for `domain` (company_name,
    domain, dimensions, cached_at, ...) if one that has not expired
    exists, else None.
    """
    entry = _without_retired(results.newest_fresh_entry(domain, engine=settings.answer_engine, method=ANSWER_ENGINE_METHODS[settings.answer_engine]))
    return entry if entry is not None and _made_with_current_questions(domain, entry) else None


def get_cached_result_with_id(domain: str) -> tuple[str, dict] | None:
    """Like get_cached_result, with the diagnosis id: (diagnosis_id, entry), or None."""
    found = results.newest_fresh_with_id(domain, engine=settings.answer_engine, method=ANSWER_ENGINE_METHODS[settings.answer_engine])
    if found is None:
        return None
    entry = _without_retired(found[1])
    return (found[0], entry) if _made_with_current_questions(domain, entry) else None


def get_result_by_diagnosis_id(diagnosis_id: str) -> dict | None:
    """The stored entry of one diagnosis run, expired or not, or None. This is what a page reload asks for."""
    return _without_retired(results.entry_by_diagnosis_id(diagnosis_id))


def get_previous_provenance(domain: str) -> dict | None:
    """
    The `provenance` of whatever entry currently exists for `domain`
    (expired or not), or None — including for entries stored before
    provenance was recorded. The frontend only compares scores when the
    previous and current method/question-set versions match. Call this
    BEFORE save_result adds the new entry.
    """
    entry = _without_retired(results.newest_entry(domain, settings.answer_engine))
    if entry is None:
        return None
    provenance = entry.get("provenance")
    return provenance if isinstance(provenance, dict) else None


def get_previous_citation_interval(domain: str) -> dict | None:
    """
    {mentions, total, ci_low, ci_high} from the previous result's
    citation_visibility details, or None if there is no previous result
    or it predates the interval fields. Lets the frontend tell a real
    change from noise (overlapping intervals). Call this BEFORE save_result.
    """
    entry = _without_retired(results.newest_entry(domain, settings.answer_engine))
    if entry is None:
        return None
    for dim in entry.get("dimensions") or []:
        if isinstance(dim, dict) and dim.get("dimension") == "citation_visibility":
            details = dim.get("details") or {}
            if details.get("ci_low") is None or details.get("ci_high") is None:
                return None
            return {key: details.get(key) for key in ("mentions", "total", "ci_low", "ci_high")}
    return None


def update_cached_competitors(domain: str, competitors: list[dict] | None, comparison: dict | None) -> dict | None:
    """
    Replace the competitor list and comparison stored with `domain`'s entry,
    leaving everything else, including `cached_at`, untouched (recounting
    competitors from stored answers does not make the diagnosis any newer).
    Returns the updated entry, or None if there is no entry.
    """
    return _without_retired(results.replace_competitors(domain, competitors, comparison))


def get_previous_scores(domain: str) -> dict | None:
    """
    Return {dimension: score} from whatever entry currently exists for
    `domain`, regardless of whether it is still within the cache time — an
    expired entry's scores still count as "the previous result" for a
    before/after comparison. Returns None if no entry exists at all (this
    domain has never been checked before), which the caller should treat
    as "nothing to compare against", not as all-zero scores.

    Call this BEFORE save_result adds the new entry for the same domain.
    """
    entry = _without_retired(results.newest_entry(domain, settings.answer_engine))
    if entry is None:
        return None
    dimensions = entry.get("dimensions")
    if not isinstance(dimensions, list):
        return None
    scores = {
        dim["dimension"]: dim["score"]
        for dim in dimensions
        if isinstance(dim, dict) and "dimension" in dim and "score" in dim
    }
    return scores or None


def save_result(domain: str, result: dict, diagnosis_id: str | None = None) -> dict:
    """
    Store `result` (a dict with company_name/domain/dimensions) for
    `domain`, stamped with the current time, and return the stored entry
    (result plus `cached_at`) so the caller can return it immediately
    without a second read.

    Saving the same `diagnosis_id` again returns the row already stored
    and adds nothing, so a retry of one run is safe.
    """
    return results.add_result(domain, result, cache_ttl(), diagnosis_id or str(uuid.uuid4()))
