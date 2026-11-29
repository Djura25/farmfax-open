"""The cube adapter on in-memory rasters shaped like ``datacube.Datacube.load`` output.

Runs where numpy, xarray and rioxarray are installed (Cube-in-a-Box); skipped elsewhere.
"""

import importlib.util
import json
import unittest
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from farm_economics import parse_farm_season
from farm_economics.model import Crop

HAS_RASTER = all(importlib.util.find_spec(m) for m in ("numpy", "xarray", "rioxarray"))
SEASON = json.loads(
    (Path(__file__).resolve().parent.parent / "examples" / "season-2025.json").read_text(
        encoding="utf-8"
    )
)


def box(x0, y0, x1, y1):
    return {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}


def season(*outlines):
    doc = deepcopy(SEASON)
    for field, outline in zip(doc["fields"], outlines):
        field["geometry"] = outline
    return parse_farm_season(doc)


def grid(bands, crs="EPSG:4326", x0=20.0, y0=45.05, step=0.01, times=None, nodata=None):
    """Bands of rows × columns (or time × rows × columns), pixel (0, 0) at the top left."""
    import numpy as np
    import rioxarray  # noqa: F401  (registers .rio)
    import xarray as xr

    first = np.asarray(next(iter(bands.values())))
    rows, cols = first.shape[-2:]
    coords = {
        "y": y0 - step * (np.arange(rows) + 0.5),
        "x": x0 + step * (np.arange(cols) + 0.5),
    }
    dims = ("y", "x")
    if times is not None:
        dims = ("time", "y", "x")
        coords["time"] = np.array(times, dtype="datetime64[ns]")
    ds = xr.Dataset({name: (dims, np.asarray(v)) for name, v in bands.items()}, coords=coords)
    ds = ds.rio.write_crs(crs)
    if nodata is not None:
        for name in bands:
            ds[name] = ds[name].rio.write_nodata(nodata)
    return ds


class FakeCube:
    def __init__(self, dataset):
        self.dataset = dataset
        self.queries = []

    def load(self, **query):
        self.queries.append(query)
        return self.dataset


# Pixel (row r, column c) covers lon 20.00 + c·0.01 … and lat 45.05 − r·0.01 downwards.
# A field strictly inside columns 1–2 of row 3: lon 20.0105–20.0295, lat 45.0105–45.0195.
FIELD = box(20.0105, 45.0105, 20.0295, 45.0195)
VALUES = [[float(10 * r + c) for c in range(5)] for r in range(5)]  # pixel (3, 1) = 31


@unittest.skipUnless(HAS_RASTER, "needs numpy, xarray and rioxarray (Cube-in-a-Box)")
class CubeForecastTest(unittest.TestCase):
    def forecast(self, dataset, outlines, **options):
        from farm_economics.cube import Bands, forecast_from_cube

        bands = options.pop("bands", Bands("p50"))
        cube = FakeCube(dataset)
        result = forecast_from_cube(cube, season(*outlines), "m2_yield", bands, time="2026", **options)
        return (*result, cube)

    def test_mean_over_the_pixels_a_field_touches(self):
        doc, skipped, cube = self.forecast(grid({"p50": VALUES}), [FIELD, None])
        self.assertEqual(doc["forecasts"][0]["yieldPerHa"]["expected"], "31.500")  # (31 + 32) / 2
        self.assertEqual(doc["forecasts"][0]["fieldId"], "field-north")
        self.assertEqual(doc["forecasts"][0]["crop"], {"name": "Winter wheat", "eppoCode": "TRZAW"})
        self.assertEqual(skipped, [{"fieldId": "field-south", "reason": "no_outline"}])
        query = cube.queries[0]
        self.assertEqual(query["product"], "m2_yield")
        self.assertEqual(query["crs"], "EPSG:4326")
        self.assertEqual(query["x"], (20.0105, 20.0295))
        self.assertEqual(query["y"], (45.0105, 45.0195))
        self.assertEqual(query["measurements"], ["p50"])

    def test_nodata_pixels_are_left_out(self):
        values = [row[:] for row in VALUES]
        values[3][1] = -9999.0
        doc, _, _ = self.forecast(grid({"p50": values}, nodata=-9999.0), [FIELD])
        self.assertEqual(doc["forecasts"][0]["yieldPerHa"]["expected"], "32.000")

    def test_field_without_valid_pixels_is_skipped(self):
        values = [[-9999] * 5 for _ in range(5)]
        outside = box(21.0, 46.0, 21.01, 46.01)
        doc, skipped, _ = self.forecast(grid({"p50": values}, nodata=-9999), [FIELD, outside])
        self.assertEqual(doc["forecasts"], [])
        self.assertEqual([s["reason"] for s in skipped], ["no_data", "no_data"])

    def test_field_smaller_than_a_pixel_takes_that_pixel(self):
        tiny = box(20.0121, 45.0121, 20.0129, 45.0129)  # inside pixel (3, 1)
        doc, _, _ = self.forecast(grid({"p50": VALUES}), [tiny])
        self.assertEqual(doc["forecasts"][0]["yieldPerHa"]["expected"], "31.000")

    def test_bounds_scale_and_crop(self):
        from farm_economics.cube import Bands

        low = [[7.0] * 5 for _ in range(5)]  # above the expected 6.0: kept at it
        bands = {"p10": low, "p50": [[6.0] * 5 for _ in range(5)], "p90": [[7.2] * 5 for _ in range(5)]}
        doc, _, cube = self.forecast(
            grid(bands),
            [FIELD],
            bands=Bands("p50", "p10", "p90"),
            scale=Decimal(1000),
            crop=Crop("Maize", "ZEAMX"),
        )
        item = doc["forecasts"][0]
        self.assertEqual(item["yieldPerHa"], {"low": "6000.000", "expected": "6000.000", "high": "7200.000"})
        self.assertEqual(item["crop"], {"name": "Maize", "eppoCode": "ZEAMX"})
        self.assertEqual(cube.queries[0]["measurements"], ["p10", "p50", "p90"])
        self.assertEqual(doc["unit"], "kg")

    def test_latest_time_step_is_used(self):
        older = [[1.0] * 5 for _ in range(5)]
        newer = [[2.0] * 5 for _ in range(5)]
        dataset = grid({"p50": [older, newer]}, times=["2026-05-01", "2026-06-01"])
        doc, _, _ = self.forecast(dataset, [FIELD])
        self.assertEqual(doc["forecasts"][0]["yieldPerHa"]["expected"], "2.000")

    def test_projected_grid(self):
        from pyproj import Transformer

        # 250 m pixels in UTM 34N, column c holding the value c, centred on the field.
        east, north = Transformer.from_crs(4326, 32634, always_xy=True).transform(20.02, 45.015)
        values = [[float(c) for c in range(40)] for _ in range(40)]
        dataset = grid(
            {"p50": values}, crs="EPSG:32634", x0=east - 20 * 250, y0=north + 20 * 250, step=250.0
        )
        doc, _, _ = self.forecast(dataset, [FIELD])
        expected = Decimal(doc["forecasts"][0]["yieldPerHa"]["expected"])
        # About 1.5 km east-west: the mean of the columns around the middle one (19–20).
        self.assertTrue(Decimal(18) < expected < Decimal(22), expected)

    def test_result_feeds_outlook(self):
        from farm_economics import field_outlook, parse_yield_forecast

        bands = {"p50": [[6000.0] * 5 for _ in range(5)]}
        doc, _, _ = self.forecast(grid(bands), [FIELD])
        outlook = field_outlook(season(FIELD), parse_yield_forecast(doc))
        self.assertEqual(outlook["fields"][0]["marginPerHa"]["expected"], "320.00")


if __name__ == "__main__":
    unittest.main()
