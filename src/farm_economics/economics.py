"""Farm economics on top of yield forecasts: what a field is expected to earn, and which crop pays.

Every function is pure: documents in, plain JSON-ready dictionaries out. Money is rounded to
cents half up, quantities to three decimals; nothing is computed in floating point.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .model import Crop, FarmSeason, Forecast, InvalidDocument, Price, YieldForecast, YieldRange

_CENT = Decimal("0.01")
_MILLI = Decimal("0.001")
_PRICE = Decimal("0.0001")
_BOUNDS = ("low", "expected", "high")


def money(value: Decimal) -> str:
    return str(value.quantize(_CENT, rounding=ROUND_HALF_UP))


def unit_price(value: Decimal) -> str:
    """Four decimals: a price per kg in euros needs more than cents."""
    return str(value.quantize(_PRICE, rounding=ROUND_HALF_UP))


def quantity(value: Decimal) -> str:
    return str(value.quantize(_MILLI, rounding=ROUND_HALF_UP))


def _per(amount: Decimal, divisor: Decimal) -> Decimal | None:
    return None if divisor == 0 else amount / divisor


def _opt(value: Decimal | None, fmt=money) -> str | None:
    return None if value is None else fmt(value)


def _price_lookup(*price_lists: list[Price]) -> dict[tuple[str, str], Decimal]:
    """Prices by (crop key, unit); a later list replaces an earlier one."""
    prices: dict[tuple[str, str], Decimal] = {}
    for price_list in price_lists:
        for price in price_list:
            prices[(price.crop.key, price.unit)] = price.price
    return prices


def _crop_json(crop: Crop) -> dict[str, Any]:
    return {"name": crop.name, "eppoCode": crop.eppo_code}


def _range_json(values: dict[str, Decimal], fmt=money) -> dict[str, str]:
    return {bound: fmt(values[bound]) for bound in _BOUNDS}


def _margins(
    yield_per_ha: YieldRange, price: Decimal, cost_per_ha: Decimal, area_ha: Decimal
) -> dict[str, Any]:
    per_ha = {b: getattr(yield_per_ha, b) * price - cost_per_ha for b in _BOUNDS}
    return {
        "revenue": _range_json({b: getattr(yield_per_ha, b) * price * area_ha for b in _BOUNDS}),
        "margin": _range_json({b: per_ha[b] * area_ha for b in _BOUNDS}),
        "marginPerHa": _range_json(per_ha),
    }


def field_outlook(season: FarmSeason, forecast: YieldForecast) -> dict[str, Any]:
    """Each field of the season with the forecast for its crop: expected revenue and margin at
    the low, expected and high yield, cost per unit (the break-even price) and break-even yield.

    The costs are the season's costs so far; the price is the forecast's, else the season's
    average sale price of the crop.
    """
    forecasts = {(f.field_id, f.crop.key): f for f in forecast.forecasts}
    prices = _price_lookup(season.prices, forecast.prices)
    rows = []
    for field in season.fields:
        cost = field.costs["total"]
        cost_per_ha = _per(cost, field.area_ha)
        row: dict[str, Any] = {
            "fieldId": field.id,
            "name": field.name,
            "crop": _crop_json(field.crop),
            "areaHa": str(field.area_ha),
            "cost": money(cost),
            "costPerHa": _opt(cost_per_ha),
            "unit": forecast.unit,
            "price": None,
            "expectedYield": None,
            "revenue": None,
            "margin": None,
            "marginPerHa": None,
            "costPerUnit": None,
            "breakEvenYieldPerHa": None,
            "missing": [],
        }
        rows.append(row)
        match = forecasts.get((field.id, field.crop.key))
        if match is None:
            row["missing"].append("forecast")
            continue
        y = match.yield_per_ha
        expected_total = y.expected * field.area_ha
        row["expectedYield"] = _range_json(
            {b: getattr(y, b) * field.area_ha for b in _BOUNDS}, quantity
        )
        # Cost per unit at the expected yield is also the lowest price that covers the costs.
        row["costPerUnit"] = _opt(_per(cost, expected_total))
        price = prices.get((field.crop.key, forecast.unit))
        if price is None:
            row["missing"].append("price")
            continue
        row["price"] = unit_price(price)
        if cost_per_ha is not None:
            row.update(_margins(y, price, cost_per_ha, field.area_ha))
            row["breakEvenYieldPerHa"] = _opt(_per(cost_per_ha, price), quantity)
    return {"currency": season.currency, "season": season.season_name, "fields": rows}


def crop_costs_per_ha(history: list[FarmSeason]) -> dict[str, tuple[Crop, Decimal]]:
    """What a hectare of each crop has cost the farm: all its costs over all its area, across
    the given seasons (so a large field weighs more than a small one)."""
    _same_currency(history)
    totals: dict[str, tuple[Crop, Decimal, Decimal]] = {}
    for season in history:
        for field in season.fields:
            if field.area_ha == 0:
                continue
            crop, cost, area = totals.get(field.crop.key, (field.crop, Decimal(0), Decimal(0)))
            totals[field.crop.key] = (crop, cost + field.costs["total"], area + field.area_ha)
    return {key: (crop, cost / area) for key, (crop, cost, area) in totals.items()}


def _same_currency(history: list[FarmSeason]) -> str:
    currencies = {season.currency for season in history}
    if len(currencies) != 1:
        raise InvalidDocument("history: every season must be in one currency")
    return currencies.pop()


def rank_crops(history: list[FarmSeason], forecast: YieldForecast) -> dict[str, Any]:
    """For each field, the crops forecast on it ranked by expected margin per hectare (ties by
    the low margin, the safer one first). A crop's cost per hectare comes from the farm's own
    history; prices from the forecast, else the latest season of the history that has one."""
    if not history:
        raise InvalidDocument("history: at least one season is needed")
    currency = _same_currency(history)
    costs = crop_costs_per_ha(history)
    prices = _price_lookup(*(season.prices for season in history), forecast.prices)
    areas: dict[str, Decimal] = {}
    for season in history:  # the latest season's area wins
        for field in season.fields:
            areas[field.id] = field.area_ha

    by_field: dict[str, list[Forecast]] = {}
    for item in forecast.forecasts:
        by_field.setdefault(item.field_id, []).append(item)

    fields = []
    for field_id, items in by_field.items():
        ranked, skipped = [], []
        for item in items:
            known = costs.get(item.crop.key)
            price = prices.get((item.crop.key, forecast.unit))
            missing = [name for name, v in (("cost", known), ("price", price)) if v is None]
            if missing:
                skipped.append({"crop": _crop_json(item.crop), "missing": missing})
                continue
            assert known is not None and price is not None
            cost_per_ha = known[1]
            per_ha = {b: getattr(item.yield_per_ha, b) * price - cost_per_ha for b in _BOUNDS}
            ranked.append(
                {
                    "crop": _crop_json(item.crop),
                    "costPerHa": money(cost_per_ha),
                    "price": unit_price(price),
                    "yieldPerHa": _range_json(
                        {b: getattr(item.yield_per_ha, b) for b in _BOUNDS}, quantity
                    ),
                    "marginPerHa": _range_json(per_ha),
                    "breakEvenYieldPerHa": _opt(_per(cost_per_ha, price), quantity),
                    "_sort": (per_ha["expected"], per_ha["low"]),
                }
            )
        ranked.sort(key=lambda row: row["_sort"], reverse=True)
        for row in ranked:
            del row["_sort"]
        fields.append(
            {
                "fieldId": field_id,
                "areaHa": str(areas[field_id]) if field_id in areas else None,
                "crops": ranked,
                "skipped": skipped,
            }
        )
    return {"currency": currency, "unit": forecast.unit, "fields": fields}
