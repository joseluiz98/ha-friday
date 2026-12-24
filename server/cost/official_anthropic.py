"""Official Claude API cost from Anthropic's Usage and Cost Analytics API (beta): USD for each day and model."""
import json
import re
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import ledger

KEY_FILE = "anthropic-admin-key"  # an Admin API key; the key that calls the model is refused here
URL = "https://api.anthropic.com/v1/organizations/analytics/cost"
HEADERS = {"anthropic-version": "2023-06-01", "anthropic-beta": "analytics-usage-cost-2026-08-24"}
BRL_PER_USD = 5.87  # Anthropic charges USD on a card: rate of 22/12/2026 (5.67) + 3.5% IOF
DAYS, SPAN = 40, 30  # one request covers at most 31 days


def _utc(day):
    return datetime(day.year, day.month, day.day, tzinfo=ledger.BRT).astimezone(timezone.utc)


def _when(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def fetch(key, first, last, http):
    """{day: {model: USD}} for the days, in Brazil time, that Anthropic already has complete."""
    rows, complete, start = [], None, first
    while start <= last:
        end = min(start + timedelta(days=SPAN), last + timedelta(days=1))
        query = {"starting_at": _utc(start).strftime("%Y-%m-%dT%H:%M:%SZ"), "ending_at": _utc(end).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "time_bucket_width": "1h", "group_by[]": "model", "limit": 1000}
        while True:
            resp = http("GET", f"{URL}?{urllib.parse.urlencode(query)}", {**HEADERS, "x-api-key": key}, None)
            rows += resp["data"]
            if resp.get("data_refreshed_at"):
                seen = _when(resp["data_refreshed_at"])
                complete = max(complete, seen) if complete else seen
            if not resp.get("has_more"):
                break
            query["page"] = resp["next_page"]
        start = end
    out, day = {}, first
    while complete and day <= last and _utc(day + timedelta(days=1)) <= complete:
        out[day.isoformat()] = {}  # a complete day with no row cost nothing
        day += timedelta(days=1)
    for r in rows:
        models = out.get(_when(r["starting_at"]).astimezone(ledger.BRT).date().isoformat())
        if models is None:
            continue
        if r["cost"]["currency"] != "USD":
            raise RuntimeError(f"moeda inesperada: {r['cost']['currency']}")
        model = re.sub(r"-\d{8}$", "", r["group"].get("model") or "claude (outros)")  # our records have no snapshot date
        models[model] = models.get(model, 0.0) + float(r["cost"]["amount"]) / 100  # the amount is in cents
    return out


def pull(state_dir, http, secrets, today=None):
    """Days written, or None without a key."""
    key_f = Path(state_dir) / KEY_FILE
    if not key_f.exists():
        return None
    key = key_f.read_text().strip()
    secrets.add(key)
    today = today or datetime.now(ledger.BRT).date()
    days = fetch(key, max(date(2026, 1, 1), today - timedelta(days=DAYS)), today - timedelta(days=1), http)
    by_month = {}
    for day, models in days.items():
        by_month.setdefault(day[:7], {})[day] = models
    out = Path(state_dir) / "official"
    out.mkdir(parents=True, exist_ok=True)
    for month, new in by_month.items():
        f = out / f"anthropic-{month}.json"
        cur = {"days": {**_load(f), **new}, "pulled_at": datetime.now(timezone.utc).isoformat()}
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, ensure_ascii=False))
        tmp.replace(f)
    return len(days)


def _load(path):
    try:
        return json.loads(path.read_text())["days"]
    except (OSError, ValueError, KeyError):
        return {}


def by_day(state_dir):
    """{day: {model: USD}} of every stored month."""
    return {date.fromisoformat(d): models for f in sorted((Path(state_dir) / "official").glob("anthropic-*.json"))
            for d, models in _load(f).items()}


def add_to(official, usd_by_day_model, state_dir):
    """Puts Claude into the closed days of the Google invoice, in BRL. A day with our usage and no cost from Anthropic
    (no Admin key, or the key of another organization) uses our list price, so Claude never counts as free."""
    invoiced = by_day(state_dir)
    ours = {}
    for (day, model), usd in usd_by_day_model.items():
        if model.startswith("claude-") and usd > 0:
            ours.setdefault(day, {})[model] = usd
    for day, o in official.items():
        models = invoiced.get(day)
        if not models:
            models = ours.get(day, {})
            o["claude_estimated"] = bool(models)
        if o["closed"]:
            for model, usd in models.items():
                o["by_model"][model] = o["by_model"].get(model, 0.0) + usd * BRL_PER_USD
                o["total_brl"] += usd * BRL_PER_USD
