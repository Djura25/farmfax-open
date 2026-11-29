import contextlib
import io
import json
import unittest
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from farm_economics import (
    InvalidDocument,
    crop_costs_per_ha,
    field_outlook,
    parse_farm_season,
    parse_yield_forecast,
    rank_crops,
)
from farm_economics.__main__ import main
from farm_economics.economics import money

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
SEASON = json.loads((EXAMPLES / "season-2025.json").read_text(encoding="utf-8"))
FORECAST = json.loads((EXAMPLES / "forecast-2026.json").read_text(encoding="utf-8"))


def by_id(rows, field_id):
    return next(row for row in rows if row["fieldId"] == field_id)


class OutlookTest(unittest.TestCase):
    def setUp(self):
        self.result = field_outlook(parse_farm_season(SEASON), parse_yield_forecast(FORECAST))

    def test_margin_at_low_expected_and_high_yield(self):
        north = by_id(self.result["fields"], "field-north")
        self.assertEqual(north["costPerHa"], "1000.00")
        self.assertEqual(north["price"], "0.2200")
        self.assertEqual(
            north["expectedYield"],
            {"low": "48000.000", "expected": "60000.000", "high": "70000.000"},
        )
        self.assertEqual(
            north["revenue"], {"low": "10560.00", "expected": "13200.00", "high": "15400.00"}
        )
        self.assertEqual(north["margin"], {"low": "560.00", "expected": "3200.00", "high": "5400.00"})
        self.assertEqual(north["marginPerHa"], {"low": "56.00", "expected": "320.00", "high": "540.00"})
        self.assertEqual(north["missing"], [])

    def test_cost_per_unit_and_break_even(self):
        north = by_id(self.result["fields"], "field-north")
        self.assertEqual(north["costPerUnit"], "0.17")  # 10000 / 60000
        self.assertEqual(north["breakEvenYieldPerHa"], "4545.455")  # 1000 / 0.22
        south = by_id(self.result["fields"], "field-south")
        self.assertEqual(south["costPerUnit"], "0.13")  # 9600 / 72000
        self.assertEqual(south["breakEvenYieldPerHa"], "6000.000")  # 1200 / 0.20

    def test_field_without_forecast_or_price_says_what_is_missing(self):
        forecast = deepcopy(FORECAST)
        forecast["forecasts"] = [f for f in forecast["forecasts"] if f["fieldId"] != "field-south"]
        season = deepcopy(SEASON)
        season["prices"] = []
        result = field_outlook(parse_farm_season(season), parse_yield_forecast(forecast))
        self.assertEqual(by_id(result["fields"], "field-south")["missing"], ["forecast"])
        north = by_id(result["fields"], "field-north")
        self.assertEqual(north["missing"], ["price"])
        self.assertIsNone(north["margin"])
        self.assertEqual(north["costPerUnit"], "0.17")

    def test_forecast_price_replaces_season_price(self):
        forecast = deepcopy(FORECAST)
        forecast["prices"] = [
            {"crop": {"name": "Wheat", "eppoCode": "TRZAW"}, "unit": "kg", "price": "0.215"}
        ]
        result = field_outlook(parse_farm_season(SEASON), parse_yield_forecast(forecast))
        north = by_id(result["fields"], "field-north")
        self.assertEqual(north["price"], "0.2150")
        # 6000 kg × 0.215 − 1000, not rounded to a price of 0.22 first.
        self.assertEqual(north["marginPerHa"]["expected"], "290.00")


class RankTest(unittest.TestCase):
    def test_crops_ranked_by_expected_margin_per_ha(self):
        result = rank_crops([parse_farm_season(SEASON)], parse_yield_forecast(FORECAST))
        north = by_id(result["fields"], "field-north")
        self.assertEqual([c["crop"]["eppoCode"] for c in north["crops"]], ["ZEAMX", "TRZAW"])
        # Maize on North: 9500 kg × 0.20 − 1200 (the farm's maize cost per ha).
        self.assertEqual(north["crops"][0]["marginPerHa"]["expected"], "700.00")
        self.assertEqual(north["crops"][0]["marginPerHa"]["low"], "0.00")
        self.assertEqual(north["areaHa"], "10.0000")

    def test_crop_without_history_or_price_is_skipped(self):
        result = rank_crops([parse_farm_season(SEASON)], parse_yield_forecast(FORECAST))
        south = by_id(result["fields"], "field-south")
        self.assertEqual([c["crop"]["eppoCode"] for c in south["crops"]], ["ZEAMX"])
        self.assertEqual(south["skipped"][0]["missing"], ["cost", "price"])

    def test_cost_per_ha_weighs_by_area_across_seasons(self):
        later = deepcopy(SEASON)
        later["season"]["name"] = "2026"
        north = later["fields"][0]
        north["areaHa"] = "30.0000"
        north["costs"]["total"] = "36000.00"
        costs = crop_costs_per_ha([parse_farm_season(SEASON), parse_farm_season(later)])
        # (10000 + 36000) / (10 + 30) = 1150, not the average of 1000 and 1200.
        self.assertEqual(costs["TRZAW"][1], Decimal("1150"))

    def test_seasons_in_different_currencies_are_refused(self):
        other = deepcopy(SEASON)
        other["currency"] = "RSD"
        with self.assertRaises(InvalidDocument):
            rank_crops(
                [parse_farm_season(SEASON), parse_farm_season(other)],
                parse_yield_forecast(FORECAST),
            )


class ValidationTest(unittest.TestCase):
    def test_amounts_must_be_decimal_strings(self):
        season = deepcopy(SEASON)
        season["fields"][0]["areaHa"] = 10.5
        with self.assertRaisesRegex(InvalidDocument, r"fields\[0\]\.areaHa"):
            parse_farm_season(season)

    def test_yield_bounds_must_be_in_order(self):
        forecast = deepcopy(FORECAST)
        forecast["forecasts"][0]["yieldPerHa"]["low"] = "9000"
        with self.assertRaisesRegex(InvalidDocument, r"forecasts\[0\]\.yieldPerHa"):
            parse_yield_forecast(forecast)

    def test_money_rounds_half_up_without_floats(self):
        self.assertEqual(money(Decimal("2.675")), "2.68")
        self.assertEqual(money(Decimal("-0.005")), "-0.01")


class CliTest(unittest.TestCase):
    def test_outlook_and_rank_print_json(self):
        for args in (
            ["outlook", "--season", str(EXAMPLES / "season-2025.json")],
            ["rank", "--history", str(EXAMPLES / "season-2025.json")],
        ):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = main([*args, "--forecast", str(EXAMPLES / "forecast-2026.json")])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out.getvalue())["currency"], "EUR")

    def test_bad_input_exits_with_error(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = main(["rank", "--history", "missing.json", "--forecast", "missing.json"])
        self.assertEqual(code, 1)
        self.assertIn("error:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
