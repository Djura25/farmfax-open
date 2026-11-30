# FarmFax Open

Open, Apache-2.0 farm economics and agronomy code. Its first part is **farm-economics-cube**, described below.

## farm-economics-cube

Field-level farm economics on top of yield forecasts. Give it what a farm spent and harvested
on each field, and a yield forecast per field (for example from the NOSTRADAMUS M2 crop
suitability and yield module), and it answers:

- **outlook**: what each field is expected to earn this season at the low, expected and high
  yield, the cost per unit (also the lowest price that covers the costs) and the break-even
  yield per hectare;
- **rank**: for each field, the crops forecast on it ranked by expected margin per hectare,
  using what a hectare of each crop has cost this farm in past seasons.

It works with any farm management system that can write the open input format below; it
needs nothing else. Money is never computed in floating point: amounts are decimal strings in,
decimal strings out, rounded to cents half up.

## Run

Python 3.10 or newer, no other dependencies.

```bash
pip install .
farm-economics outlook --season examples/season-2025.json --forecast examples/forecast-2026.json
farm-economics rank --history examples/season-2025.json --forecast examples/forecast-2026.json
```

Without installing: `PYTHONPATH=src python -m farm_economics outlook ...`.

From Python:

```python
from farm_economics import field_outlook, parse_farm_season, parse_yield_forecast

result = field_outlook(parse_farm_season(season_json), parse_yield_forecast(forecast_json))
```

## Forecasts from an Open Data Cube

**Status: experimental.** The adapter is tested only on in-memory rasters shaped like the
output of `datacube.Datacube.load` (see [Tests](#tests)). Neither it nor the `cube-forecast`
command has been run against a real Open Data Cube product yet. `outlook` and `rank` do not
depend on it.

`cube-forecast` is meant to read a yield forecast product from an Open Data Cube (such as the
NOSTRADAMUS M2 crop suitability and yield module) and write the yield-forecast document for
the fields of a season that have an outline. It needs `datacube`, `numpy` and `rioxarray`,
as in the Cube-in-a-Box environment (`ghcr.io/livingearthlab/cube-in-a-box`).

```bash
farm-economics cube-forecast --season season.json --product <product>   --band-expected <band> [--band-low <band> --band-high <band>]   --time 2026 [--scale 1000] [--crop-name Maize --crop-eppo ZEAMX] > forecast.json
farm-economics outlook --season season.json --forecast forecast.json
```

For each field the cube is loaded over the field's bounding box and each band is averaged
over the pixels the field touches, nodata left out (a 250 m pixel is larger than many
fields, so every touched pixel counts, each with the same weight). With several time steps
the latest is used. `--scale` turns band values into the unit per hectare (1000 for t/ha
into kg/ha). Fields without an outline or without valid pixels are left out and named on
standard error. `--output-crs` and `--resolution` are for products without a grid of their
own. From Python: `farm_economics.cube.forecast_from_cube(datacube.Datacube(), ...)`.

## Input

- [`schema/farm-season.schema.json`](schema/farm-season.schema.json): one season of a farm:
  currency (ISO 4217), fields with area in hectares, crop (name and EPPO code), optional
  GeoJSON outline, costs by component, harvest and revenue, and average sale prices.
- [`schema/yield-forecast.schema.json`](schema/yield-forecast.schema.json): yield per hectare
  per field and crop as low / expected / high (e.g. the 10th, 50th and 90th percentile), in one
  unit, with optional expected prices.

Crops match by EPPO code, or by name when a crop has none. Amounts and quantities must be
strings (`"1234.50"`); a JSON number is refused, because it may already have lost digits.
See [`examples/`](examples/).

## Tests

```bash
PYTHONPATH=src python -m unittest discover -s tests
```

21 tests: 13 cover `outlook`, `rank` and the command line and run anywhere. The other 8 cover
the cube adapter on in-memory rasters; they need numpy, xarray and rioxarray and are skipped
without them:

```bash
pip install numpy xarray rioxarray
PYTHONPATH=src python -m unittest discover -s tests
```

The Cube-in-a-Box image has these libraries:

```bash
docker run --rm -v "$PWD:/work" -w /work -e PYTHONPATH=src   ghcr.io/livingearthlab/cube-in-a-box:20260709 python -m unittest discover -s tests
```

## Licence

Apache License 2.0 (see [LICENSE](LICENSE) and [NOTICE](NOTICE)).
