"""Target-price math and variant market-price resolution."""

from __future__ import annotations

import json
import logging
import math

from app.models.card import CardPrices, EbayExportSettings, select_priced_variant
from app.services.price_enrichment import CONDITION_MULTIPLIERS

logger = logging.getLogger(__name__)


def condition_adjusted_price(market_price: float, condition: str) -> float:
    multiplier = CONDITION_MULTIPLIERS.get(condition, 1.0)
    return round(market_price * multiplier, 2)


def _load_pricing_settings() -> EbayExportSettings:
    """Load the user's pricing config from the Settings page (persisted
    EbayExportSettings), falling back to defaults if unset/invalid."""
    # Imported lazily to avoid a settings_db <-> inventory_db circular import.
    from app.db.settings_db import get_ebay_export_settings

    raw = get_ebay_export_settings()
    if raw:
        try:
            return EbayExportSettings(**raw)
        except (TypeError, ValueError):
            logger.warning("Invalid persisted eBay export settings; using defaults for price audit")
    return EbayExportSettings()


def compute_target_price(market_price: float, settings: EbayExportSettings) -> float:
    """Target listing price for a (condition-adjusted) market price.

    Mirrors compute_listing_price so the audit target matches what the app would
    actually list the card at: add the configured pricing adjustment, apply the
    floor, and optionally round to .99 — all pulled from the Settings page.
    """
    adjusted = round(market_price + settings.pricing_adjustment, 2)
    floor = max(0.01, settings.floor_price)
    result = adjusted if market_price > floor else round(max(floor, adjusted), 2)
    if settings.round_to_99:
        result = round(math.floor(result) + 0.99, 2)
    return result


def _get_variant_market_price(
    tcgplayer_price_market: float | None,
    tcgplayer_prices_json: str | None,
    finish: str,
) -> tuple[float | None, int | None]:
    """Returns (market_price, product_id) for the best matching variant."""
    if finish and tcgplayer_prices_json:
        try:
            prices = CardPrices.from_tcgcsv(json.loads(tcgplayer_prices_json))
            variant = select_priced_variant(prices, finish)
            if variant is not None:
                return variant.market, variant.product_id
        except (json.JSONDecodeError, ValueError):
            pass
    # Fallback: card-level market price, no reliable product_id
    return tcgplayer_price_market, None


def _tcgplayer_url_for_product(product_id: int | None, fallback_url: str | None) -> str | None:
    if product_id:
        return f"https://www.tcgplayer.com/product/{product_id}"
    return fallback_url
