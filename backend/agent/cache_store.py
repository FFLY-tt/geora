"""
Cache of the agent routes, keyed by domain and a cache name, fresh for 24 hours. technical_package and
answer_capsules use different names so their data never mixes. The answers live in the agent_results table
(shared.db). If the database cannot be reached these functions raise shared.db.DatabaseUnavailable and the API
answers 503.
"""

from datetime import timedelta

from shared.db.repositories import agent_results

CACHE_TTL = timedelta(hours=24)


def get_cached(cache_name: str, domain: str) -> dict | None:
    """The stored entry for `domain` under `cache_name` if it is younger than CACHE_TTL, else None."""
    return agent_results.newest_fresh(cache_name, domain)


def save_cached(cache_name: str, domain: str, result: dict) -> dict:
    """Store `result`, stamped with the current time, and return the stored entry (result plus `cached_at`)."""
    return agent_results.add(cache_name, domain, result, CACHE_TTL)
