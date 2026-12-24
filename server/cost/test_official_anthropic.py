import io
import json
import tempfile
import unittest
import urllib.parse
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timezone
from pathlib import Path

import cost_report as cr
import ledger
import official
import official_anthropic as oa

M = 1_000_000
HAIKU = "claude-haiku-5-5"
TODAY = date(2027, 1, 20)
SKU = {"F": "gemini-3.8-flash"}


def api_row(start, cents, model=HAIKU, currency="USD"):
    return {"starting_at": start, "ending_at": start, "group": {"model": model},
            "cost": {"currency": currency, "amount": str(cents), "list_amount": "0", "requests": 1}}


class Api:
    """Answers each request with the rows inside its range, two in a page."""
    def __init__(self, rows, refreshed="2027-01-20T09:00:00Z"):
        self.rows, self.refreshed, self.calls = rows, refreshed, []

    def __call__(self, method, url, headers=None, body=None):
        q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}
        self.calls.append((q, headers))
        rows = [r for r in self.rows if q["starting_at"] <= r["starting_at"] < q["ending_at"]]
        i = int(q.get("page", 0))
        more = i + 2 < len(rows)
        return {"data": rows[i:i + 2], "has_more": more, "next_page": str(i + 2) if more else None,
                "data_refreshed_at": self.refreshed}


class FetchTest(unittest.TestCase):
    def test_days_are_brazilian_and_cents_become_dollars(self):
        api = Api([api_row("2027-01-11T02:00:00Z", "150.5"), api_row("2027-01-11T03:00:00Z", 100),
                   api_row("2027-01-11T04:00:00Z", 25)])
        got = oa.fetch("K", date(2027, 1, 10), date(2027, 1, 12), api)
        self.assertEqual(got, {"2027-01-10": {HAIKU: 1.505}, "2027-01-11": {HAIKU: 1.25}, "2027-01-12": {}})
        self.assertEqual(api.calls[0][0]["starting_at"], "2027-01-10T03:00:00Z")
        self.assertEqual(api.calls[0][1]["x-api-key"], "K")

    def test_a_long_range_is_split_and_counts_each_row_once(self):
        api = Api([api_row("2026-12-15T12:00:00Z", 100), api_row("2027-01-10T03:00:00Z", 100),
                   api_row("2027-01-15T12:00:00Z", 100)])
        got = oa.fetch("K", date(2026, 12, 11), date(2027, 1, 19), api)
        self.assertEqual(sum(sum(m.values()) for m in got.values()), 3.0)
        for q, _ in api.calls:
            span = oa._when(q["ending_at"]) - oa._when(q["starting_at"])
            self.assertLessEqual(span.days, 31)

    def test_a_day_that_is_not_complete_is_left_out(self):
        api = Api([api_row("2027-01-19T12:00:00Z", 100)], refreshed="2027-01-19T20:00:00Z")
        self.assertEqual(list(oa.fetch("K", date(2027, 1, 18), date(2027, 1, 19), api)), ["2027-01-18"])

    def test_the_snapshot_date_is_not_part_of_the_model(self):
        api = Api([api_row("2027-01-15T12:00:00Z", 100, model=HAIKU + "-20261007"), api_row("2027-01-15T13:00:00Z", 100)])
        self.assertEqual(oa.fetch("K", date(2027, 1, 15), date(2027, 1, 15), api), {"2027-01-15": {HAIKU: 2.0}})

    def test_no_data_yet_writes_nothing(self):
        self.assertEqual(oa.fetch("K", date(2027, 1, 18), date(2027, 1, 19), Api([], refreshed=None)), {})


class PullTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name)

    def test_without_a_key_it_asks_nothing(self):
        self.assertIsNone(oa.pull(self.state, None, set()))

    def test_pull_updates_its_days_and_keeps_the_older_ones(self):
        (self.state / oa.KEY_FILE).write_text("sk-test\n")
        (self.state / "official").mkdir()
        f = self.state / "official" / "anthropic-2026-12.json"
        f.write_text(json.dumps({"days": {"2026-12-01": {HAIKU: 9.0}, "2026-12-20": {HAIKU: 9.0}}}))
        oa.pull(self.state, Api([api_row("2026-12-20T12:00:00Z", 100)]), set(), today=TODAY)
        days = oa.by_day(self.state)
        self.assertEqual((days[date(2026, 12, 1)], days[date(2026, 12, 20)]), ({HAIKU: 9.0}, {HAIKU: 1.0}))

    def test_a_failure_hides_the_key_and_makes_the_service_fail(self):
        (self.state / oa.KEY_FILE).write_text("sk-test")

        def http(*a, **k):
            raise RuntimeError("HTTP 401: bad key sk-test")
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            self.assertEqual(official.main(state_dir=self.state, http=http), 1)
        self.assertIn("HTTP 401", err.getvalue())
        self.assertNotIn("sk-test", err.getvalue())


class ReportTest(unittest.TestCase):
    """Closed days 10 and 11, open day 20: USD 1 of Haiku each, at list price."""
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name)
        (self.state / "official").mkdir()
        ledger.append([ledger.make_record(datetime(2027, 1, d, 15, tzinfo=timezone.utc), f"b{d}", "brain", "main_chat",
                                          HAIKU, "s", None, {"output_text": 2 * M}) for d in (10, 11, 20)], self.state)
        self.google({"2027-01-10": 50.0, "2027-01-11": 50.0})

    def google(self, days):
        (self.state / "official" / "2027-01.json").write_text(json.dumps({"pulled_at": "2027-01-20T10:00:00+00:00", "days": {
            d: [{"sku_id": "F", "cost": c, "credits": 0.0}] for d, c in days.items()}}))

    def anthropic(self, days):
        (self.state / "official" / "anthropic-2027-01.json").write_text(json.dumps({"days": days}))

    def ctx(self):
        return cr.Ctx(self.state, TODAY, SKU)

    def go(self, *argv):
        return cr.run(list(argv), state_dir=self.state, today=TODAY, sku_map=SKU)

    def test_without_an_admin_key_claude_costs_its_list_price(self):
        ctx = self.ctx()
        self.assertAlmostEqual(ctx.official[date(2027, 1, 10)]["total_brl"], 50 + oa.BRL_PER_USD)
        self.assertEqual([round(ctx.est(r), 2) for r in ctx.records], [5.87, 5.87, 5.87])
        self.assertIn("sem custo oficial da Anthropic", self.go("day", "2027-01-10"))

    def test_the_cost_from_anthropic_wins_and_sets_the_open_day(self):
        self.anthropic({"2027-01-10": {HAIKU: 1.2}, "2027-01-11": {HAIKU: 1.2}})
        ctx = self.ctx()
        self.assertEqual([round(ctx.est(r), 2) for r in ctx.records], [7.04, 7.04, 7.04])
        self.assertAlmostEqual(ctx.others(date(2027, 1, 10)), 50.0)
        out = self.go("month", "2027-01")
        self.assertIn("Total do mês: R$ 121,13", out)
        self.assertIn("Custo oficial da Anthropic até: 11/01", out)

    def test_the_key_of_another_organization_does_not_make_claude_free(self):
        self.anthropic({"2027-01-10": {}, "2027-01-11": {}})
        self.assertAlmostEqual(self.ctx().official[date(2027, 1, 10)]["total_brl"], 50 + oa.BRL_PER_USD)

    def test_claude_with_no_usage_record_goes_to_others(self):
        self.anthropic({"2027-01-10": {HAIKU: 1.0, "claude-sonnet-5-6": 2.0}})
        self.assertAlmostEqual(self.ctx().others(date(2027, 1, 10)), 50 + 2 * oa.BRL_PER_USD)

    def test_the_google_rate_does_not_change(self):
        self.anthropic({"2027-01-10": {HAIKU: 1.0}})
        self.assertEqual(self.ctx().factor(TODAY), (7.4, "padrão 7,4"))


if __name__ == "__main__":
    unittest.main()
