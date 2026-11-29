"""Reading the open documents (schema/*.schema.json) into plain objects, refusing bad input.

Amounts and quantities stay ``Decimal``: a farm's money never passes through a float.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

SCHEMA_VERSION = "0.1"
UNITS = ("kg", "l", "pcs")
COST_COMPONENTS = ("work", "machines", "fuel", "materials", "general", "travel", "total")

_DECIMAL = re.compile(r"^-?\d+(\.\d+)?$")
_CURRENCY = re.compile(r"^[A-Z]{3}$")


class InvalidDocument(ValueError):
    """The input does not follow the schema; the message names the place."""


@dataclass(frozen=True)
class Crop:
    name: str
    eppo_code: str | None

    @property
    def key(self) -> str:
        """Crops match by EPPO code, or by name when there is none."""
        return self.eppo_code or self.name.casefold()


@dataclass(frozen=True)
class Price:
    crop: Crop
    unit: str
    price: Decimal


@dataclass(frozen=True)
class Field:
    id: str
    name: str
    area_ha: Decimal
    crop: Crop
    costs: dict[str, Decimal]
    harvested_quantity: Decimal | None
    harvested_unit: str | None
    revenue: Decimal
    geometry: dict[str, Any] | None = None


@dataclass(frozen=True)
class FarmSeason:
    currency: str
    season_name: str
    fields: list[Field]
    prices: list[Price]


@dataclass(frozen=True)
class YieldRange:
    low: Decimal
    expected: Decimal
    high: Decimal


@dataclass(frozen=True)
class Forecast:
    field_id: str
    crop: Crop
    yield_per_ha: YieldRange


@dataclass(frozen=True)
class YieldForecast:
    unit: str
    forecasts: list[Forecast]
    prices: list[Price]


def _obj(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise InvalidDocument(f"{where}: expected an object")
    return value


def _list(value: Any, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise InvalidDocument(f"{where}: expected an array")
    return value


def _str(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise InvalidDocument(f"{where}: expected a non-empty string")
    return value


def _decimal(value: Any, where: str) -> Decimal:
    # Strings only: a JSON number may already have lost digits in the producer's float.
    if not isinstance(value, str) or not _DECIMAL.match(value):
        raise InvalidDocument(f"{where}: expected a decimal string such as \"12.50\"")
    return Decimal(value)


def _unit(value: Any, where: str) -> str:
    if value not in UNITS:
        raise InvalidDocument(f"{where}: expected one of {', '.join(UNITS)}")
    return value


def _geometry(value: Any, where: str) -> dict[str, Any] | None:
    if value is None:
        return None
    obj = _obj(value, where)
    if obj.get("type") not in ("Polygon", "MultiPolygon") or not isinstance(
        obj.get("coordinates"), list
    ):
        raise InvalidDocument(f"{where}: expected a GeoJSON Polygon or MultiPolygon")
    return obj


def _version(doc: dict[str, Any]) -> None:
    if doc.get("schemaVersion") != SCHEMA_VERSION:
        raise InvalidDocument(f"schemaVersion: expected \"{SCHEMA_VERSION}\"")


def _crop(value: Any, where: str) -> Crop:
    obj = _obj(value, where)
    eppo = obj.get("eppoCode")
    if eppo is not None:
        eppo = _str(eppo, f"{where}.eppoCode").upper()
    return Crop(name=_str(obj.get("name"), f"{where}.name"), eppo_code=eppo)


def _prices(value: Any, where: str) -> list[Price]:
    prices = []
    for i, item in enumerate(_list(value if value is not None else [], where)):
        at = f"{where}[{i}]"
        obj = _obj(item, at)
        prices.append(
            Price(
                crop=_crop(obj.get("crop"), f"{at}.crop"),
                unit=_unit(obj.get("unit"), f"{at}.unit"),
                price=_decimal(obj.get("price"), f"{at}.price"),
            )
        )
    return prices


def parse_farm_season(value: Any) -> FarmSeason:
    doc = _obj(value, "document")
    _version(doc)
    currency = doc.get("currency")
    if not isinstance(currency, str) or not _CURRENCY.match(currency):
        raise InvalidDocument("currency: expected an ISO 4217 code such as \"EUR\"")
    season = _obj(doc.get("season"), "season")
    fields = []
    for i, item in enumerate(_list(doc.get("fields"), "fields")):
        at = f"fields[{i}]"
        obj = _obj(item, at)
        area = _decimal(obj.get("areaHa"), f"{at}.areaHa")
        if area < 0:
            raise InvalidDocument(f"{at}.areaHa: must not be negative")
        costs_obj = _obj(obj.get("costs"), f"{at}.costs")
        costs = {key: _decimal(costs_obj.get(key), f"{at}.costs.{key}") for key in COST_COMPONENTS}
        harvested = obj.get("harvested")
        quantity = unit = None
        if harvested is not None:
            h = _obj(harvested, f"{at}.harvested")
            quantity = _decimal(h.get("quantity"), f"{at}.harvested.quantity")
            unit = _unit(h.get("unit"), f"{at}.harvested.unit")
        revenue = obj.get("revenue", "0")
        fields.append(
            Field(
                id=_str(obj.get("id"), f"{at}.id"),
                name=_str(obj.get("name"), f"{at}.name"),
                area_ha=area,
                crop=_crop(obj.get("crop"), f"{at}.crop"),
                costs=costs,
                harvested_quantity=quantity,
                harvested_unit=unit,
                revenue=_decimal(revenue, f"{at}.revenue"),
                geometry=_geometry(obj.get("geometry"), f"{at}.geometry"),
            )
        )
    return FarmSeason(
        currency=currency,
        season_name=_str(season.get("name"), "season.name"),
        fields=fields,
        prices=_prices(doc.get("prices"), "prices"),
    )


def parse_yield_forecast(value: Any) -> YieldForecast:
    doc = _obj(value, "document")
    _version(doc)
    forecasts = []
    for i, item in enumerate(_list(doc.get("forecasts"), "forecasts")):
        at = f"forecasts[{i}]"
        obj = _obj(item, at)
        y = _obj(obj.get("yieldPerHa"), f"{at}.yieldPerHa")
        low = _decimal(y.get("low"), f"{at}.yieldPerHa.low")
        expected = _decimal(y.get("expected"), f"{at}.yieldPerHa.expected")
        high = _decimal(y.get("high"), f"{at}.yieldPerHa.high")
        if not (Decimal(0) <= low <= expected <= high):
            raise InvalidDocument(f"{at}.yieldPerHa: expected 0 <= low <= expected <= high")
        forecasts.append(
            Forecast(
                field_id=_str(obj.get("fieldId"), f"{at}.fieldId"),
                crop=_crop(obj.get("crop"), f"{at}.crop"),
                yield_per_ha=YieldRange(low, expected, high),
            )
        )
    return YieldForecast(
        unit=_unit(doc.get("unit"), "unit"),
        forecasts=forecasts,
        prices=_prices(doc.get("prices"), "prices"),
    )
