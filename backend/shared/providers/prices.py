"""The price table (prices.json, kept in git) and the cost of one call. An unknown price gives an empty cost, never a guess."""

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

PRICE_FILE = Path(__file__).with_name("prices.json")
MILLION = Decimal(1_000_000)


def load_prices(path: Path = PRICE_FILE) -> dict:
    """The models section of the price file: {"provider/model": {...}}."""
    return json.loads(path.read_text(encoding="utf-8"))["models"]


def is_peak(entry: dict, at: datetime) -> bool:
    """True when `at` (any time zone) falls inside one of the model's peak windows, which are in UTC."""
    moment = at.astimezone(timezone.utc)
    return any(
        moment.weekday() in window["weekdays"] and window["start_hour"] <= moment.hour + moment.minute / 60 < window["end_hour"]
        for window in entry.get("peak_windows_utc", [])
    )


def estimate_cost_usd(
    provider: str, model: str | None, tokens_in: int | None, tokens_out: int | None, prices: dict | None = None,
    *, cache_hit_tokens: int | None = None, at: datetime | None = None, search_queries_billable: int | None = None,
) -> Decimal | None:
    """
    The cost of one call in US dollars from the token counts, or None when it cannot be known: the model is not in
    the table, a price it needs is null, or the answer did not say how many tokens were used.

    `tokens_in` counts every prompt token. `cache_hit_tokens` of them were served from the provider's cache and cost the
    cache hit price, the rest cost the normal input price. A model with peak windows costs `off_peak_multiplier` times the
    listed price outside them, judged from `at` (the time of the call, UTC). A per request fee is added when the model
    has `per_request_usd`. A model with `search_per_1000_usd` adds that price for `search_queries_billable` searches (the ones
beyond its free allowance); without the count the cost is unknown.
    """
    entry = (prices if prices is not None else load_prices()).get(f"{provider}/{model}")
    if entry is None or tokens_in is None or tokens_out is None:
        return None
    hit = cache_hit_tokens or 0
    if hit > tokens_in:
        return None
    price_in, price_out = entry.get("input_per_million_usd"), entry.get("output_per_million_usd")
    price_hit = entry.get("cache_hit_input_per_million_usd")
    if price_in is None or price_out is None or (hit and price_hit is None):
        return None
    total = (Decimal(str(price_in)) * (tokens_in - hit) + Decimal(str(price_out)) * tokens_out) / MILLION
    if hit:
        total += Decimal(str(price_hit)) * hit / MILLION
    if entry.get("peak_windows_utc") and not is_peak(entry, at or datetime.now(timezone.utc)):
        total *= Decimal(str(entry.get("off_peak_multiplier", 1)))
    if entry.get("search_per_1000_usd") is not None and search_queries_billable is not None:
        total += Decimal(str(entry["search_per_1000_usd"])) * search_queries_billable / 1000
    elif "search_per_1000_usd" in entry:
        return None  # a search price that is not known, or a count of billable searches that is not known
    if "per_request_usd" in entry:
        if entry["per_request_usd"] is None:
            return None
        total += Decimal(str(entry["per_request_usd"]))
    return total
