"""Command line: python -m farm_economics outlook|rank|cube-forecast ... (JSON on standard
output)."""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .economics import field_outlook, rank_crops
from .model import UNITS, Crop, InvalidDocument, parse_farm_season, parse_yield_forecast


def _load(path: str) -> Any:
    # JSON numbers stay numbers, so the parser refuses them: amounts must be decimal strings.
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="farm_economics", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    outlook = commands.add_parser("outlook", help="expected margin of each field this season")
    outlook.add_argument("--season", required=True, help="farm season document (JSON)")
    outlook.add_argument("--forecast", required=True, help="yield forecast document (JSON)")

    rank = commands.add_parser("rank", help="crops ranked by expected margin per field")
    rank.add_argument(
        "--history", required=True, nargs="+", help="farm season documents, oldest first"
    )
    rank.add_argument("--forecast", required=True, help="yield forecast document (JSON)")

    cube = commands.add_parser(
        "cube-forecast",
        help="yield forecast per field from an Open Data Cube product (e.g. NOSTRADAMUS M2)",
    )
    cube.add_argument("--season", required=True, help="farm season document with outlines")
    cube.add_argument("--product", required=True, help="Open Data Cube product name")
    cube.add_argument("--band-expected", required=True, help="band of the expected yield")
    cube.add_argument("--band-low", help="band of the low yield (e.g. 10th percentile)")
    cube.add_argument("--band-high", help="band of the high yield (e.g. 90th percentile)")
    cube.add_argument(
        "--time", required=True, nargs="+", help="a year or date, or a start and an end date"
    )
    cube.add_argument("--unit", default="kg", choices=UNITS, help="unit of the yield per ha")
    cube.add_argument(
        "--scale", default="1", help="factor from band values to unit per ha (1000: t to kg)"
    )
    cube.add_argument("--crop-name", help="forecast this crop on every field, not its own")
    cube.add_argument("--crop-eppo", help="EPPO code of --crop-name")
    cube.add_argument("--output-crs", help="for products without a grid of their own")
    cube.add_argument(
        "--resolution", type=float, help="pixel size in --output-crs units (with --output-crs)"
    )

    args = parser.parse_args(argv)
    if args.command == "cube-forecast":
        return _cube_forecast(args)
    try:
        forecast = parse_yield_forecast(_load(args.forecast))
        if args.command == "outlook":
            result = field_outlook(parse_farm_season(_load(args.season)), forecast)
        else:
            history = [parse_farm_season(_load(path)) for path in args.history]
            result = rank_crops(history, forecast)
    except (InvalidDocument, OSError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


def _cube_forecast(args: argparse.Namespace) -> int:
    from .cube import Bands, forecast_from_cube

    try:
        scale = Decimal(args.scale)
    except InvalidOperation:
        print("error: --scale: expected a number", file=sys.stderr)
        return 1
    if args.crop_eppo and not args.crop_name:
        print("error: --crop-eppo needs --crop-name", file=sys.stderr)
        return 1
    if (args.output_crs is None) != (args.resolution is None):
        print("error: --output-crs and --resolution go together", file=sys.stderr)
        return 1
    load_options = {}
    if args.output_crs:
        # Square pixels, north up: datacube takes (y, x) with a negative y step.
        load_options = {
            "output_crs": args.output_crs,
            "resolution": (-args.resolution, args.resolution),
        }
    crop = None
    if args.crop_name:
        crop = Crop(args.crop_name, args.crop_eppo.upper() if args.crop_eppo else None)
    try:
        import datacube
    except ImportError:
        print("error: cube-forecast needs datacube (e.g. in Cube-in-a-Box)", file=sys.stderr)
        return 1
    try:
        season = parse_farm_season(_load(args.season))
        result, skipped = forecast_from_cube(
            datacube.Datacube(app="farm-economics"),
            season,
            args.product,
            Bands(args.band_expected, args.band_low, args.band_high),
            time=args.time[0] if len(args.time) == 1 else tuple(args.time),
            unit=args.unit,
            scale=scale,
            crop=crop,
            load_options=load_options,
        )
    except (InvalidDocument, OSError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for item in skipped:
        print(f"skipped {item['fieldId']}: {item['reason']}", file=sys.stderr)
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
