"""List-price cost in USD from token records. Prices in prices.json (USD per 1M tokens)."""
import json
from datetime import date, datetime
from pathlib import Path

from ledger import BRT

TIER_FACTOR = {"flex": 0.5}  # Google: the Flex queue costs half of the list price
PROMPT_FIELDS = ("input_text", "input_audio", "cache_read_text", "cache_read_audio", "cache_write_5m", "cache_write_1h")
PRICES_PATH = Path(__file__).with_name("prices.json")


def load_prices(path=PRICES_PATH):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def price_for(prices, model, day):
    model = model.removeprefix("models/")
    best = None
    for e in prices.get(model, []):
        if date.fromisoformat(e["effective_from"]) <= day:
            if best is None or e["effective_from"] > best["effective_from"]:
                best = e
    return best


def list_cost_usd(record, prices, day=None):
    if day is None:
        day = datetime.fromisoformat(record["ts"]).astimezone(BRT).date()
    p = price_for(prices, record["model"], day)
    if p is None:
        return None
    t = record["tokens"]
    cache = p.get("cache_read")
    mapping = (
        ("input_text", p.get("input_text")),
        ("input_audio", p.get("input_audio")),
        ("cache_read_text", cache if cache is not None else p.get("input_text")),
        ("cache_read_audio", cache if cache is not None else p.get("input_audio")),
        ("cache_write_5m", p.get("cache_write_5m")),
        ("cache_write_1h", p.get("cache_write_1h")),
        ("output_text", p.get("output_text")),
        ("output_audio", p.get("output_audio")),
        ("reasoning", p.get("output_text")),
    )
    total = 0.0
    for field, price in mapping:
        n = t.get(field, 0)
        if n > 0:
            if price is None:
                return None
            total += n * price / 1_000_000
    long = p.get("long_prompt")  # each call over the limit pays the higher price for all its tokens, cache included
    if long and sum(t.get(f, 0) for f in PROMPT_FIELDS) > long["over"]:
        total *= long["factor"]
    return total * TIER_FACTOR.get(record.get("service_tier"), 1.0)
