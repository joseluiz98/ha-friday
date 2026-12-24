import unittest
from datetime import date, datetime, timezone

import ledger
import pricing

P = pricing.load_prices()
M = 1_000_000


def r(model, day=(2026, 10, 23), **tok):
    return ledger.make_record(datetime(*day, 15, tzinfo=timezone.utc), "x", "brain", "o", model, None, None, tok)


class PricingTest(unittest.TestCase):
    def test_flash_price_doubles_2027(self):
        rec = r("gemini-3.8-flash", input_text=M)
        self.assertAlmostEqual(pricing.list_cost_usd(rec, P, date(2026, 12, 31)), 0.75)
        self.assertAlmostEqual(pricing.list_cost_usd(rec, P, date(2027, 1, 1)), 1.50)

    def test_live_audio_and_text(self):
        rec = r("gemini-3.8-live", input_audio=M, output_audio=M, output_text=M)
        self.assertAlmostEqual(pricing.list_cost_usd(rec, P), 3 + 12 + 4.5)

    def test_gemini4_live_costs_the_same_as_38_live(self):
        rec = r("gemini-4-live", input_audio=M, output_audio=M, output_text=M)
        self.assertAlmostEqual(pricing.list_cost_usd(rec, P, date(2026, 12, 14)), 3 + 12 + 4.5)

    def test_cache_falls_back_to_input_price(self):
        self.assertAlmostEqual(pricing.list_cost_usd(r("gemini-3.8-live", cache_read_audio=M), P), 3.00)
        self.assertAlmostEqual(pricing.list_cost_usd(r("gemini-3.8-flash", cache_read_text=M), P), 0.075)

    def test_reasoning_priced_as_output(self):
        self.assertAlmostEqual(pricing.list_cost_usd(r("gemini-3.8-flash", reasoning=M), P), 3.75)

    def test_flex_queue_costs_half(self):
        rec = r("gemini-3.8-flash", input_text=M)
        self.assertAlmostEqual(pricing.list_cost_usd({**rec, "service_tier": "flex"}, P), 0.375)
        self.assertAlmostEqual(pricing.list_cost_usd({**rec, "service_tier": "standard"}, P), 0.75)

    def test_haiku_prices_each_kind_of_token(self):
        rec = r("claude-haiku-5-5", input_text=10_000, cache_read_text=50_000, cache_write_5m=20_000,
                cache_write_1h=20_000, output_text=1_000)  # exactly 100,000 of prompt: still the low price
        self.assertAlmostEqual(pricing.list_cost_usd(rec, P), (1_000 + 500 + 2_500 + 4_000 + 500) / M)

    def test_haiku_long_prompt_costs_five_times_for_all_its_tokens(self):
        rec = r("claude-haiku-5-5", input_text=1, cache_read_text=100_000, output_text=1_000)
        self.assertAlmostEqual(pricing.list_cost_usd(rec, P), 5 * (0.1 + 1_000 + 500) / M)

    def test_long_output_does_not_make_a_long_prompt(self):
        self.assertAlmostEqual(pricing.list_cost_usd(r("claude-haiku-5-5", output_text=M), P), 0.50)

    def test_unknown_model_returns_none(self):
        self.assertIsNone(pricing.list_cost_usd(r("gemini-9", input_text=5), P))
        self.assertIsNone(pricing.price_for(P, "gemini-3.8-flash", date(2025, 1, 1)))
        self.assertIsNotNone(pricing.price_for(P, "models/gemini-3.8-flash", date(2026, 5, 1)))

    def test_audio_on_text_only_model_returns_none(self):
        self.assertIsNone(pricing.list_cost_usd(r("gemini-3.8-flash", input_audio=10), P))


if __name__ == "__main__":
    unittest.main()
