"""Yield forecasts per field read from an Open Data Cube product (such as NOSTRADAMUS M2).

For each field with an outline, the cube is loaded over the field's bounding box and the
forecast bands are averaged over the pixels the field touches. The result is a yield-forecast
document (schema/yield-forecast.schema.json) for ``outlook`` and ``rank``.

Needs ``numpy`` and ``rioxarray`` (and ``datacube`` for a real cube), as in the
Cube-in-a-Box environment; the rest of the package does not.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

from .economics import quantity
from .model import SCHEMA_VERSION, Crop, FarmSeason

WGS84 = "EPSG:4326"


class Cube(Protocol):
    """What is used of ``datacube.Datacube``: its ``load``."""

    def load(self, **query: Any) -> Any: ...


@dataclass(frozen=True)
class Bands:
    """Band names of the product: the expected yield, and optionally its low and high bounds
    (e.g. the 10th and 90th percentile). A missing bound is the expected value."""

    expected: str
    low: str | None = None
    high: str | None = None

    def names(self) -> list[str]:
        return list(dict.fromkeys(b for b in (self.low, self.expected, self.high) if b))


def bounding_box(geometry: dict[str, Any]) -> tuple[tuple[float, float], tuple[float, float]]:
    """(min, max) longitude and latitude of a GeoJSON Polygon or MultiPolygon."""
    xs: list[float] = []
    ys: list[float] = []

    def walk(coords: Any) -> None:
        if coords and isinstance(coords[0], (int, float)):
            xs.append(float(coords[0]))
            ys.append(float(coords[1]))
        else:
            for item in coords:
                walk(item)

    walk(geometry["coordinates"])
    return (min(xs), max(xs)), (min(ys), max(ys))


def field_mean(band: Any, geometry: dict[str, Any]) -> float | None:
    """Mean of the band over the pixels the field touches, nodata left out; None when the
    field covers no valid pixel. Every touched pixel counts: a 250 m pixel is larger than
    many fields, which would otherwise get no value at all.

    shortcut: touched pixels weigh equally, not by the share of the field in them; weigh by
    area when the cube's resolution comes close to the size of the fields.
    """
    import numpy as np
    from rioxarray.exceptions import NoDataInBounds

    nodata = band.rio.nodata
    values = band.astype("float64")
    if nodata is not None and not math.isnan(nodata):
        values = values.where(band != nodata)
    values = values.rio.write_nodata(np.nan)
    try:
        clipped = values.rio.clip([geometry], crs=WGS84, all_touched=True, drop=True)
    except NoDataInBounds:
        return None
    data = np.asarray(clipped.values, dtype="float64")
    valid = np.isfinite(data)
    return float(data[valid].mean()) if valid.any() else None


def _with_crs(band: Any, dataset: Any) -> Any:
    """rioxarray reads the CRS datacube writes; older datacube keeps it only on the dataset."""
    if band.rio.crs is None:
        crs = getattr(dataset, "crs", None) or dataset.odc.crs
        band = band.rio.write_crs(str(crs))
    return band


def _to_yield(mean: float, scale: Decimal) -> Decimal:
    # A raster mean is a measurement, not money: a float is fine until here.
    return max(Decimal(repr(mean)) * scale, Decimal(0))


def forecast_from_cube(
    cube: Cube,
    season: FarmSeason,
    product: str,
    bands: Bands,
    *,
    time: Any,
    unit: str = "kg",
    scale: Decimal = Decimal(1),
    crop: Crop | None = None,
    source: str | None = None,
    load_options: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """The yield-forecast document for the season's fields, and the fields left out with why
    (``no_outline``, ``no_data``).

    ``scale`` turns the band's values into ``unit`` per hectare (1000 for tonnes into kg).
    The forecast is for each field's own crop, or ``crop`` for all of them (to compare an
    alternative crop). With several time steps the latest is used.
    """
    forecasts: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for field in season.fields:
        if field.geometry is None:
            skipped.append({"fieldId": field.id, "reason": "no_outline"})
            continue
        x, y = bounding_box(field.geometry)
        dataset = cube.load(
            product=product,
            x=x,
            y=y,
            crs=WGS84,
            time=time,
            measurements=bands.names(),
            **(load_options or {}),
        )
        if not dataset.data_vars or dataset.sizes.get("time", 1) == 0:
            skipped.append({"fieldId": field.id, "reason": "no_data"})
            continue
        if "time" in dataset.dims:
            dataset = dataset.isel(time=-1)
        means = {
            name: field_mean(_with_crs(dataset[name], dataset), field.geometry)
            for name in bands.names()
        }
        expected_mean = means[bands.expected]
        if expected_mean is None:
            skipped.append({"fieldId": field.id, "reason": "no_data"})
            continue
        expected = _to_yield(expected_mean, scale)
        low_mean = means[bands.low] if bands.low else None
        high_mean = means[bands.high] if bands.high else None
        # Bounds averaged over pixels with gaps may cross the expected value: keep them around it.
        low = min(_to_yield(low_mean, scale), expected) if low_mean is not None else expected
        high = max(_to_yield(high_mean, scale), expected) if high_mean is not None else expected
        target = crop or field.crop
        forecasts.append(
            {
                "fieldId": field.id,
                "crop": {"name": target.name, "eppoCode": target.eppo_code},
                "yieldPerHa": {
                    "low": quantity(low),
                    "expected": quantity(expected),
                    "high": quantity(high),
                },
            }
        )
    document = {
        "schemaVersion": SCHEMA_VERSION,
        "source": source or f"Open Data Cube product {product}",
        "unit": unit,
        "forecasts": forecasts,
    }
    return document, skipped
