import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models.card import CardPrice, CardPrices, finish_to_variant_key
from app.services.price_enrichment import compute_listing_price
from tests.conftest import _make_card, _make_settings

# -- finish_to_variant_key --


class TestFinishToVariantKey:
    def test_standard_mappings(self):
        assert finish_to_variant_key("Normal") == "normal"
        assert finish_to_variant_key("Holo") == "holofoil"
        assert finish_to_variant_key("Reverse Holo") == "reverse_holofoil"
        assert finish_to_variant_key("1st Edition Holo") == "first_edition_holofoil"
        assert finish_to_variant_key("1st Edition Normal") == "first_edition_normal"


# -- compute_listing_price --


class TestComputeListingPrice:
    def test_finish_specific_price(self):
        card = _make_card(
            tcgplayer_price_market=5.0,
            tcgplayer_prices=CardPrices(
                holofoil=CardPrice(market=5.0, low=4.0),
                normal=CardPrice(market=1.0, low=0.5),
            ),
        )
        settings = _make_settings(pricing_rule="market")

        assert compute_listing_price(card, settings, "NM", "Normal") == 1.0
        assert compute_listing_price(card, settings, "NM", "Holo") == 5.0

    def test_fallback_to_top_level_when_finish_has_no_data(self):
        card = _make_card(
            tcgplayer_price_market=5.0,
            tcgplayer_prices=CardPrices(
                holofoil=CardPrice(market=5.0),
            ),
        )
        settings = _make_settings(pricing_rule="market")

        # Normal has no data -> falls back to top-level market
        assert compute_listing_price(card, settings, "NM", "Normal") == 5.0

    def test_no_finish_uses_top_level(self):
        card = _make_card(
            tcgplayer_price_market=5.0,
            tcgplayer_prices=CardPrices(
                holofoil=CardPrice(market=5.0),
                normal=CardPrice(market=1.0),
            ),
        )
        settings = _make_settings(pricing_rule="market")

        assert compute_listing_price(card, settings, "NM", "") == 5.0
        assert compute_listing_price(card, settings, "NM") == 5.0

    def test_condition_multiplier_applied_to_finish_price(self):
        card = _make_card(
            tcgplayer_price_market=10.0,
            tcgplayer_prices=CardPrices(
                normal=CardPrice(market=10.0),
            ),
        )
        settings = _make_settings(pricing_rule="market")

        assert compute_listing_price(card, settings, "LP", "Normal") == 8.5  # 10 * 0.85

    def test_pricing_rule_respected_with_finish(self):
        card = _make_card(
            tcgplayer_price_market=5.0,
            tcgplayer_price_low=3.0,
            tcgplayer_prices=CardPrices(
                holofoil=CardPrice(market=5.0, low=3.0),
                normal=CardPrice(market=1.0, low=0.5),
            ),
        )
        settings = _make_settings(pricing_rule="low")

        assert compute_listing_price(card, settings, "NM", "Normal") == 0.99  # 0.5 < floor
        assert compute_listing_price(card, settings, "NM", "Holo") == 3.0
