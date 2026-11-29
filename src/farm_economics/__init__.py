"""Farm economics on top of yield forecasts (NOSTRADAMUS M2 and others)."""

from .economics import crop_costs_per_ha, field_outlook, rank_crops
from .model import InvalidDocument, parse_farm_season, parse_yield_forecast

__all__ = [
    "InvalidDocument",
    "crop_costs_per_ha",
    "field_outlook",
    "parse_farm_season",
    "parse_yield_forecast",
    "rank_crops",
]
__version__ = "0.1.0"
