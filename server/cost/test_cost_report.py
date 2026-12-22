import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

import cost_report as cr
import ledger

M = 1_000_000
SKU = {"F": "gemini-3.8-flash", "L": "gemini-3.8-live", "Z": "unmetered"}


def rec(day, id, source="brain", origin="main_chat", model="gemini-3.8-flash", **tok):
    ts = datetime(day.year, day.month, day.day, 15, tzinfo=timezone.utc)
    return ledger.make_record(ts, id, source, origin, model, "s", None, tok)


class ReportTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name)

    def go(self, argv, today):
        return cr.run(argv, state_dir=self.state, today=today, sku_map=SKU)

    def official(self, month, days):
        d = self.state / "official"
        d.mkdir(exist_ok=True)
        (d / f"{month}.json").write_text(json.dumps({"pulled_at": "2026-10-24T10:00:00+00:00", "days": days}))

    def test_brl_format(self):
        self.assertEqual(cr.brl(1234.5), "R$ 1.234,50")
        self.assertEqual(cr.brl(0.5), "R$ 0,50")

    def test_day_ranks_origins(self):
        d = date(2026, 10, 23)
        ledger.append([rec(d, "a", origin="main_chat", input_text=M),
                       rec(d, "b", origin="automation", input_text=5 * M),
                       rec(d, "c", source="voice", origin="voice", model="gemini-3.8-live", input_audio=M)], self.state)
        out = self.go(["day", "2026-10-23"], date(2026, 10, 24))
        i = out.index("Por origem")
        sec = out[i:]
        self.assertLess(sec.index("automation"), sec.index("main_chat"))
        self.assertIn("estimado", out)

    def test_month_uses_official_for_closed_days(self):
        d = date(2026, 10, 10)
        ledger.append([rec(d, "a", input_text=M)], self.state)
        self.official("2026-10", {"2026-10-10": [{"sku_id": "F", "cost": 100.0, "credits": 0.0}]})
        out = self.go(["month", "2026-10"], date(2026, 10, 24))
        self.assertIn("R$ 100,00", out)
        self.assertIn("1 dia(s) pelo oficial", out)
        self.assertIn("dia(s) pelo estimado", out)

    def split_month(self):
        """Voice reported at twice what Google bills; the brain is right. Days 10 to 12 are closed, 22 is open."""
        recs, days = [], {}
        for n in (10, 11, 12, 22):
            d = date(2026, 10, n)
            recs += [rec(d, f"v{n}", source="voice", origin="voice", model="models/gemini-3.8-live", input_text=20 * M),
                     rec(d, f"b{n}", input_text=6 * M), rec(d, f"l{n}", source="lucid", origin="lucid", input_text=2 * M)]
            if n != 22:
                days[f"2026-10-{n}"] = [{"sku_id": "L", "cost": 45.0, "credits": 0.0},
                                        {"sku_id": "F", "cost": 36.0, "credits": 0.0},
                                        {"sku_id": "Z", "cost": 1.0, "credits": -0.5}]
        ledger.append(recs, self.state)
        self.official("2026-10", days)

    def test_month_split_is_the_invoice_on_closed_days(self):
        self.split_month()
        out = self.go(["month", "2026-10"], date(2026, 10, 24))
        part = out[out.index("Por fonte"):out.index("Por origem")]
        value = {l.split()[0]: l.split("R$")[1].split()[0] for l in part.splitlines() if "R$" in l}
        # three closed days at the invoice + the open day at the ratio of the closed ones
        self.assertEqual(value, {"voice": "180,00", "brain": "108,00", "lucid": "36,00", "outros": "1,50"})
        self.assertIn("Total do mês: R$ 325,50", out)

    def test_parts_never_pass_the_invoice_of_a_closed_day(self):
        ledger.append([rec(date(2026, 10, n), f"b{n}", input_text=M) for n in (9, 10, 11)], self.state)
        self.official("2026-10", {
            "2026-10-09": [{"sku_id": "F", "cost": 10.0, "credits": 0.0}],
            "2026-10-10": [{"sku_id": "new", "sku": "gemini 9 surprise", "cost": 10.0, "credits": 0.0}],
            "2026-10-11": [{"sku_id": "F", "cost": 10.0, "credits": 0.0}, {"sku_id": "Z", "cost": 0.0, "credits": -4.0}]})
        out = self.go(["month", "2026-10"], date(2026, 10, 24))
        self.assertIn("Total do mês: R$ 26,00", out)
        for title in ("Por fonte", "Por origem", "Por modelo"):
            part = out[out.index(title):].split("\n\n")[0]
            self.assertIn("R$ 20,00", part)
            self.assertRegex(part, r"outros +R\$ 6,00")

    def test_a_model_uses_its_own_last_closed_days(self):
        self.split_month()
        ctx = cr.Ctx(self.state, date(2026, 10, 24), SKU)
        one = [r for r in ctx.records if r["id"] == "v22"][0]
        self.assertAlmostEqual(ctx.est(one), 45.0)
        # a count that changes: only the last closed days with that model decide
        days = {f"2026-10-{n:02d}": [{"sku_id": "L", "cost": 90.0 if n < 15 else 30.0, "credits": 0.0}] for n in range(8, 20)}
        ledger.append([rec(date(2026, 10, n), f"w{n}", source="voice", origin="voice", model="gemini-3.8-live",
                           input_text=20 * M) for n in range(8, 20) if n not in (10, 11, 12)], self.state)
        self.official("2026-10", days)
        ctx = cr.Ctx(self.state, date(2026, 10, 24), SKU)
        self.assertAlmostEqual(ctx.est([r for r in ctx.records if r["id"] == "v22"][0]), 30.0)

    def test_projection_uses_what_was_billed(self):
        for_day = lambda n: date(2026, 12, n)
        ledger.append([rec(for_day(n), f"r{n}", input_text=M) for n in range(1, 31)], self.state)
        self.official("2026-12", {for_day(n).isoformat(): [{"sku_id": "F", "cost": 2.0, "credits": 0.0}]
                                  for n in range(1, 29)})
        out = self.go(["projection"], date(2026, 12, 31))
        self.assertIn(f"Total projetado: {cr.brl(2.0 * 2 * 31)}", out)  # R$ 2 a day, and the list price doubles in 2027

    def test_projection_applies_2027_price(self):
        recs = [rec(date(2026, 12, n), f"r{n}", input_text=M) for n in range(1, 31)]
        ledger.append(recs, self.state)
        out = self.go(["projection"], date(2026, 12, 31))
        # 1M tokens/day at USD 1.50 (2027 price) * 31 days * 7.4
        self.assertIn(cr.brl(1.5 * 31 * 7.4), out)
        self.assertIn("padrão 7,4", out)

    def test_projection_averages_each_model_over_its_own_coverage(self):
        # voice metered only since 19/10: 5 days of 1M input_audio, not diluted over 30
        recs = [rec(date(2026, 10, n), f"v{n}", source="voice", origin="voice", model="gemini-3.8-live", input_audio=M)
                for n in range(19, 24)]
        ledger.append(recs, self.state)
        out = self.go(["projection"], date(2026, 10, 24))
        self.assertIn(cr.brl(3.0 * 30 * 7.4), out)
        self.assertIn("desde 19/10", out)

    def test_projection_does_not_add_a_model_that_replaced_another(self):
        voice = lambda n, model: rec(date(2026, 12, n), f"v{n}", source="voice", origin="voice", model=model, input_audio=M)
        ledger.append([voice(n, "gemini-3.8-live") for n in range(1, 27)] + [voice(n, "gemini-4-live") for n in range(27, 31)],
                      self.state)
        out = self.go(["projection"], date(2026, 12, 31))
        self.assertIn(f"Medido projetado, estimado: {cr.brl(3.0 * 7.4 * 31)}", out)

    def test_unpriced_model_listed_not_zero(self):
        d = date(2026, 10, 23)
        ledger.append([rec(d, "a", model="gemini-9", input_text=1234)], self.state)
        out = self.go(["day", "2026-10-23"], date(2026, 10, 24))
        self.assertIn("sem preço", out)
        self.assertIn("gemini-9", out)
        self.assertIn("1.234", out)

    def test_range_filters_by_origin(self):
        d = date(2026, 10, 23)
        ledger.append([rec(d, "a", origin="main_chat", input_text=M), rec(d, "b", origin="automation", input_text=M)], self.state)
        out = self.go(["range", "2026-10-23", "2026-10-23", "--origin", "automation"], date(2026, 10, 24))
        self.assertIn("1 chamada", out)

    def test_footer_reports_skipped_lines(self):
        d = date(2026, 10, 23)
        ledger.append([rec(d, "a", input_text=M)], self.state)
        with open(self.state / "usage" / "2026-10-23.ndjson", "a") as fh:
            fh.write("{broken\n")
        out = self.go(["day", "2026-10-23"], date(2026, 10, 24))
        self.assertIn("1 linha(s) inválida(s)", out)


if __name__ == "__main__":
    unittest.main()
