"""Tests for app.services.price_enrichment — compute_listing_price and helpers."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models.card import CardPrice, CardPrices
from app.services.price_enrichment import (
    _build_price_data,
    _mtg_price_data,
    _mtg_token_price_data,
    _refresh_mtg_set,
    compute_listing_price,
)
from app.services.tcgcsv_api import SetPriceIndex
from tests.conftest import _make_card, _make_settings

# ---------------------------------------------------------------------------
# compute_listing_price — condition multipliers
# ---------------------------------------------------------------------------


class TestConditionMultipliers:
    """All 5 condition multipliers applied correctly."""

    def _card_with_market(self, price=10.00):
        return _make_card(tcgplayer_price_market=price)

    def test_lp_multiplier_0_85(self):
        card = self._card_with_market(10.00)
        settings = _make_settings(pricing_rule="market", pricing_adjustment=0.0)
        result = compute_listing_price(card, settings, condition="LP")
        assert result == 8.50

    def test_mp_multiplier_0_70(self):
        card = self._card_with_market(10.00)
        settings = _make_settings(pricing_rule="market", pricing_adjustment=0.0)
        result = compute_listing_price(card, settings, condition="MP")
        assert result == 7.00

    def test_hp_multiplier_0_55(self):
        card = self._card_with_market(10.00)
        settings = _make_settings(pricing_rule="market", pricing_adjustment=0.0)
        result = compute_listing_price(card, settings, condition="HP")
        assert result == 5.50

    def test_dmg_multiplier_0_40(self):
        card = self._card_with_market(10.00)
        settings = _make_settings(pricing_rule="market", pricing_adjustment=0.0)
        result = compute_listing_price(card, settings, condition="DMG")
        assert result == 4.00

    def test_unknown_condition_defaults_to_1_0(self):
        card = self._card_with_market(10.00)
        settings = _make_settings(pricing_rule="market", pricing_adjustment=0.0)
        result = compute_listing_price(card, settings, condition="UNKNOWN")
        assert result == 10.00


# ---------------------------------------------------------------------------
# compute_listing_price — pricing rules
# ---------------------------------------------------------------------------


class TestPricingRules:
    def test_low_rule(self):
        card = _make_card(tcgplayer_price_low=3.00, tcgplayer_price_market=5.00)
        settings = _make_settings(pricing_rule="low", pricing_adjustment=0.0)
        result = compute_listing_price(card, settings)
        assert result == 3.00

    def test_mid_rule(self):
        card = _make_card(tcgplayer_price_mid=4.00, tcgplayer_price_market=5.00)
        settings = _make_settings(pricing_rule="mid", pricing_adjustment=0.0)
        result = compute_listing_price(card, settings)
        assert result == 4.00

    def test_high_rule(self):
        card = _make_card(tcgplayer_price_high=7.00, tcgplayer_price_market=5.00)
        settings = _make_settings(pricing_rule="high", pricing_adjustment=0.0)
        result = compute_listing_price(card, settings)
        assert result == 7.00

    def test_auto_rule_prefers_market(self):
        card = _make_card(
            tcgplayer_price_market=5.00,
            tcgplayer_price_low=3.00,
            tcgplayer_price_mid=4.00,
        )
        settings = _make_settings(pricing_rule="auto", pricing_adjustment=0.0)
        result = compute_listing_price(card, settings)
        assert result == 5.00

    def test_auto_rule_falls_back_to_low(self):
        card = _make_card(
            tcgplayer_price_market=None,
            tcgplayer_price_low=3.00,
            tcgplayer_price_mid=4.00,
        )
        settings = _make_settings(pricing_rule="auto", pricing_adjustment=0.0)
        result = compute_listing_price(card, settings)
        assert result == 3.00

    def test_auto_rule_falls_back_to_mid(self):
        card = _make_card(
            tcgplayer_price_market=None,
            tcgplayer_price_low=None,
            tcgplayer_price_mid=4.00,
        )
        settings = _make_settings(pricing_rule="auto", pricing_adjustment=0.0)
        result = compute_listing_price(card, settings)
        assert result == 4.00


# ---------------------------------------------------------------------------
# compute_listing_price — adjustment and floor
# ---------------------------------------------------------------------------


class TestAdjustmentAndFloor:
    def test_adjustment_applied_after_multiplier(self):
        card = _make_card(tcgplayer_price_market=10.00)
        settings = _make_settings(pricing_rule="market", pricing_adjustment=1.50)
        result = compute_listing_price(card, settings, condition="NM")
        assert result == 11.50

    def test_floor_price_enforced(self):
        card = _make_card(tcgplayer_price_market=0.50)
        settings = _make_settings(pricing_rule="market", pricing_adjustment=0.0, floor_price=0.99)
        # base_price (0.50) < floor (0.99), so floor logic applies
        result = compute_listing_price(card, settings, condition="NM")
        assert result >= 0.99

    def test_floor_holds_after_a_discount(self):
        card = _make_card(tcgplayer_price_market=3.67)
        settings = _make_settings(pricing_rule="market", pricing_adjustment=-2.0, floor_price=3.0)
        assert compute_listing_price(card, settings, condition="NM") == 3.00

    def test_floor_holds_after_discount_and_99_rounding(self):
        card = _make_card(tcgplayer_price_market=3.67)
        settings = _make_settings(pricing_rule="market", pricing_adjustment=-2.0, floor_price=3.0, round_to_99=True)
        assert compute_listing_price(card, settings, condition="NM") == 3.99

    def test_floor_holds_after_condition_multiplier(self):
        card = _make_card(tcgplayer_price_market=4.00)
        settings = _make_settings(pricing_rule="market", pricing_adjustment=0.0, floor_price=3.0)
        assert compute_listing_price(card, settings, condition="DMG") == 3.00

    def test_no_price_data_returns_none(self):
        card = _make_card(
            tcgplayer_price_market=None,
            tcgplayer_price_low=None,
            tcgplayer_price_mid=None,
            tcgplayer_price_high=None,
        )
        settings = _make_settings(pricing_rule="market")
        result = compute_listing_price(card, settings)
        assert result is None

    def test_auto_rule_no_prices_returns_none(self):
        card = _make_card(
            tcgplayer_price_market=None,
            tcgplayer_price_low=None,
            tcgplayer_price_mid=None,
            tcgplayer_price_high=None,
        )
        settings = _make_settings(pricing_rule="auto")
        result = compute_listing_price(card, settings)
        assert result is None


# ---------------------------------------------------------------------------
# compute_listing_price — finish-specific variant pricing
# ---------------------------------------------------------------------------


class TestVariantPricing:
    def test_uses_finish_specific_price(self):
        prices = CardPrices(holofoil=CardPrice(market=8.00, low=6.00))
        card = _make_card(
            tcgplayer_price_market=5.00,
            tcgplayer_prices=prices,
        )
        settings = _make_settings(pricing_rule="market", pricing_adjustment=0.0)
        result = compute_listing_price(card, settings, condition="NM", finish="Holo")
        assert result == 8.00

    def test_falls_back_to_top_level_when_variant_missing(self):
        prices = CardPrices(holofoil=CardPrice(market=None))
        card = _make_card(
            tcgplayer_price_market=5.00,
            tcgplayer_prices=prices,
        )
        settings = _make_settings(pricing_rule="market", pricing_adjustment=0.0)
        result = compute_listing_price(card, settings, condition="NM", finish="Holo")
        assert result == 5.00

    def test_no_finish_uses_top_level(self):
        prices = CardPrices(holofoil=CardPrice(market=8.00))
        card = _make_card(
            tcgplayer_price_market=5.00,
            tcgplayer_prices=prices,
        )
        settings = _make_settings(pricing_rule="market", pricing_adjustment=0.0)
        result = compute_listing_price(card, settings, condition="NM", finish="")
        assert result == 5.00


class TestRoundTo99:
    def test_rounds_up_to_99(self):
        card = _make_card(tcgplayer_price_market=5.43)
        settings = _make_settings(pricing_rule="market", round_to_99=True)
        result = compute_listing_price(card, settings, condition="NM")
        assert result == 5.99

    def test_exact_dollar_rounds_up(self):
        card = _make_card(tcgplayer_price_market=6.00)
        settings = _make_settings(pricing_rule="market", round_to_99=True)
        result = compute_listing_price(card, settings, condition="NM")
        assert result == 6.99

    def test_already_99_unchanged(self):
        card = _make_card(tcgplayer_price_market=5.99)
        settings = _make_settings(pricing_rule="market", round_to_99=True)
        result = compute_listing_price(card, settings, condition="NM")
        assert result == 5.99

    def test_floor_then_round(self):
        card = _make_card(tcgplayer_price_market=0.10)
        settings = _make_settings(pricing_rule="market", floor_price=0.99, round_to_99=True)
        result = compute_listing_price(card, settings, condition="NM")
        assert result == 0.99


# ---------------------------------------------------------------------------
# _build_price_data
# ---------------------------------------------------------------------------


class TestBuildPriceData:
    def test_transforms_subtypes_to_prices(self):
        entry = {
            "market": 5.00,
            "low": 3.00,
            "mid": 4.00,
            "high": 7.00,
            "url": "https://tcgplayer.com/card",
            "subtypes": {"Normal": {"market": 5.00}},
        }
        result = _build_price_data(entry)
        assert result["market"] == 5.00
        assert result["low"] == 3.00
        assert result["prices"] == {"Normal": {"market": 5.00}}
        assert result["url"] == "https://tcgplayer.com/card"
        assert "updated_at" in result


# ---------------------------------------------------------------------------
# MTG pricing (TCGCSV category 1, joined on productId)
# ---------------------------------------------------------------------------


def _mtg_index(by_product: dict) -> SetPriceIndex:
    return SetPriceIndex(by_number={}, by_product=by_product, collision_numbers=set())


# Shape TCGCSV returns for Sunbird Standard (LCI 262) — one product, two subtypes.
SUNBIRD_INDEX = _mtg_index(
    {
        "524417": {
            "url": "https://www.tcgplayer.com/product/524417/x",
            "subtypes": {
                "Normal": {"market": 0.13, "low": 0.01, "mid": 0.22, "high": 1000.0, "product_id": 524417},
                "Foil": {"market": 0.24, "low": 0.03, "mid": 0.25, "high": 20.0, "product_id": 524417},
            },
        }
    }
)


class TestMtgPriceData:
    def test_maps_normal_and_foil_to_scryfall_finish_names(self):
        pd = _mtg_price_data("524417", None, SUNBIRD_INDEX)
        assert set(pd["prices"]) == {"Non-Foil", "Foil"}
        assert pd["prices"]["Non-Foil"]["market"] == 0.13
        assert pd["prices"]["Foil"]["market"] == 0.24

    def test_headline_prefers_non_foil_and_carries_the_full_spread(self):
        pd = _mtg_price_data("524417", None, SUNBIRD_INDEX)
        assert (pd["market"], pd["low"], pd["mid"], pd["high"]) == (0.13, 0.01, 0.22, 1000.0)
        assert pd["url"] == "https://www.tcgplayer.com/product/524417"

    def test_etched_product_is_read_as_etched_not_foil(self):
        index = _mtg_index(
            {
                "277256": {
                    "subtypes": {"Foil": {"market": 40.75, "low": 59.97, "product_id": 277256}},
                }
            }
        )
        pd = _mtg_price_data(None, "277256", index)
        assert list(pd["prices"]) == ["Etched"]
        assert pd["market"] == 40.75

    def test_foil_only_product_headlines_on_foil(self):
        index = _mtg_index({"1": {"subtypes": {"Foil": {"market": 374.17, "product_id": 1}}}})
        assert _mtg_price_data("1", None, index)["market"] == 374.17

    def test_product_absent_from_group_returns_none_so_the_seed_survives(self):
        assert _mtg_price_data("999999", None, SUNBIRD_INDEX) is None


class TestRefreshMtgSet:
    def _seed(self, conn, rows: list[tuple]):
        for card_id, lang, number, pid in rows:
            conn.execute(
                """INSERT INTO cards (id, name, number, set_id, set_name, game, language,
                                      collector_number_raw, tcgplayer_product_id, tcgplayer_price_market)
                   VALUES (?, 'Sunbird Standard', ?, 'lci', 'The Lost Caverns of Ixalan', 'mtg', ?, ?, ?, 0.17)""",
                (card_id, number, lang, number, pid),
            )

    def test_prices_every_language_from_the_english_siblings_product(self, mem_db):
        # Only the English row carries a product id; foreign rows resolve through it.
        self._seed(
            mem_db,
            [
                ("mtg-lci-262-en", "en", "262", "524417"),
                ("mtg-lci-262-en-b", "en", "262", "524417"),
                ("mtg-lci-262-ja", "ja", "262", None),
            ],
        )
        assert _refresh_mtg_set("lci", "The Lost Caverns of Ixalan", SUNBIRD_INDEX, mem_db) == 3

        for row in mem_db.execute("SELECT id, tcgplayer_price_market, tcgplayer_url FROM cards").fetchall():
            assert row["tcgplayer_price_market"] == 0.13, row["id"]
            assert row["tcgplayer_url"] == "https://www.tcgplayer.com/product/524417"

    def test_leaves_the_scryfall_seed_on_rows_the_group_does_not_carry(self, mem_db):
        self._seed(mem_db, [("mtg-lci-999-en", "en", "999", "111")])
        assert _refresh_mtg_set("lci", "The Lost Caverns of Ixalan", SUNBIRD_INDEX, mem_db) == 0
        assert mem_db.execute("SELECT tcgplayer_price_market FROM cards").fetchone()[0] == 0.17


class TestMtgTokenPriceData:
    INDEX = _mtg_index(
        {
            "220232": {"subtypes": {"Foil": {"market": 1.20, "low": 0.49, "product_id": 220232}}},
            "220234": {"subtypes": {"Foil": {"market": 1.14, "low": 0.35, "product_id": 220234}}},
        }
    )

    def test_prices_each_physical_product_the_face_appears_on(self):
        options = json.dumps([{"product_id": 220232}, {"product_id": 220234}])
        price, rewritten = _mtg_token_price_data(options, self.INDEX)
        assert [o["prices"]["Foil"]["market"] for o in json.loads(rewritten)] == [1.20, 1.14]
        # A front-only scan cannot know which physical product it is, so the row
        # shows the cheapest rather than the most flattering guess.
        assert price["market"] == 1.14
        assert price["url"] is None

    def test_returns_none_when_no_option_is_priced(self):
        assert _mtg_token_price_data(json.dumps([{"product_id": 1}]), self.INDEX) is None
