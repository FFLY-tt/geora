"""The price table (prices.json, kept in git) and the cost of one call. An unknown price gives an empty cost, never a guess."""

import json
from decimal import Decimal
from pathlib import Path

PRICE_FILE = Path(__file__).with_name("prices.json")


def load_prices(path: Path = PRICE_FILE) -> dict:
    """The models section of the price file: {"provider/model": {...}}."""
    return json.loads(path.read_text(encoding="utf-8"))["models"]


def estimate_cost_usd(provider: str, model: str | None, tokens_in: int | None, tokens_out: int | None, prices: dict | None = None) -> Decimal | None:
    """
    The cost of one call in US dollars from the token counts, or None when it cannot be known: the model is
    not in the table, a price it needs is null, or the answer did not say how many tokens were used.
    A per request fee counts only for models that have a `per_request_usd` entry.
    """
    entry = (prices if prices is not None else load_prices()).get(f"{provider}/{model}")
    if entry is None:
        return None
    total = Decimal(0)
    for tokens, key in ((tokens_in, "input_per_million_usd"), (tokens_out, "output_per_million_usd")):
        price = entry.get(key)
        if price is None or tokens is None:
            return None
        total += Decimal(str(price)) * tokens / Decimal(1_000_000)
    if "per_request_usd" in entry:
        if entry["per_request_usd"] is None:
            return None
        total += Decimal(str(entry["per_request_usd"]))
    return total
