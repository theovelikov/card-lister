"""Tests for SKU-catalog finish enumeration and price backfill.

Covers the fix for freshly-released sets (e.g. Ascended Heroes) where the
TCGCSV price feed returns only "Normal" for a card while the bundled SKU
catalog lists its reverse-holo / pattern-variant printings. The dropdown is
driven by the card's price subtypes, so the enrichment unions the catalog's
finishes into them. See app/services/tcgplayer_export.sku_finish_subtypes and
app/services/price_enrichment._build_price_data_with_sku_finishes.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models.card import CardPrices
from app.services.price_enrichment import (
    PRODUCTID_KEYED_SET_IDS,
    _build_price_data_with_sku_finishes,
    _price_data_for_entry,
)
from app.services.tcgplayer_export import get_available_finishes_for_card, sku_finish_subtypes

# Heliolisk 64/217 (Ascended Heroes) is Normal-only in TCGCSV, but the SKU
# catalog lists Quick Ball and Energy Symbol Pattern reverse-holo printings.
_SET = "Ascended Heroes"


class TestSkuFinishSubtypes:
    def test_subtype_names_map_to_card_fields(self):
        # Keys must be TCGCSV subtype-name form so CardPrices.from_tcgcsv (and the
        # frontend mirror) resolve them to the right finish field.
        subtypes = sku_finish_subtypes(_SET, "064")
        fields = CardPrices.from_tcgcsv(subtypes).model_dump(exclude_none=True)
        assert "quick_ball_reverse_holofoil" in fields
        assert "energy_symbol_reverse_holofoil" in fields

    def test_unknown_card_returns_empty(self):
        assert sku_finish_subtypes(_SET, "99999") == {}


class TestGetAvailableFinishesForCard:
    def test_standard_finishes_ordered_first(self):
        finishes = get_available_finishes_for_card(_SET, "064")
        assert finishes[0] == "Normal"
        # variants come after any standard finishes
        assert finishes.index("Normal") < finishes.index("Quick Ball Reverse Holo")


class TestNumberCollisionFinishes:
    """Distinct cards sharing a normalized number within one set must not leak
    finishes into each other.

    Trick or Trade BOOster Bundle has Mewtwo 056/172 (Holofoil-only) and Haunter
    056/198 (Normal-only); both normalize to "56". Without a set-total guard,
    Mewtwo picked up Haunter's "Normal" finish (and vice versa). See
    sku_finish_subtypes' _totals_compatible check.
    """

    _SET = "Trick or Trade BOOster Bundle"

    def test_available_finishes_isolated_per_card(self):
        assert get_available_finishes_for_card(self._SET, "056/172") == ["Holo"]
        assert get_available_finishes_for_card(self._SET, "056/198") == ["Normal"]


class TestBuildPriceDataWithSkuFinishes:
    def _normal_only_entry(self):
        return {
            "market": 0.12,
            "low": 0.01,
            "mid": None,
            "high": None,
            "url": "https://tcgplayer.com/product/9124292",
            "subtypes": {"Normal": {"market": 0.12, "low": 0.01, "mid": None, "high": None, "product_id": 9124292}},
        }

    def test_existing_finish_not_overwritten(self):
        pd = _build_price_data_with_sku_finishes(self._normal_only_entry(), _SET, "064", "en")
        # The TCGCSV Normal price (and its product_id) must survive the union.
        assert pd["prices"]["Normal"]["market"] == 0.12
        assert pd["prices"]["Normal"]["product_id"] == 9124292

    def test_input_entry_not_mutated(self):
        entry = self._normal_only_entry()
        _build_price_data_with_sku_finishes(entry, _SET, "064", "en")
        assert set(entry["subtypes"]) == {"Normal"}


class TestCatchallSkipsSkuBackfill:
    """Catch-all / productId-keyed sets must NOT get per-(set, number) SKU finish
    backfill: many distinct products share a number there, so backfill grafts a
    sibling product's price onto the card.

    Real case: "Miscellaneous Cards & Products" (mcap) has six "Archaludon
    107/142" products. The plain Cosmos Holo (own market $0.22) was getting a
    foreign "Cosmos Holofoil" $36.33 (product_id null) injected, then the audit
    resolved finish "Cosmos Holo" to that $36.33. See
    app/services/price_enrichment._price_data_for_entry.
    """

    _SET = "Miscellaneous Cards & Products"
    _NUMBER = "107/142"

    def _own_product_entry(self):
        return {
            "market": 0.22,
            "low": 0.05,
            "mid": 0.25,
            "high": 35.0,
            "url": "https://www.tcgplayer.com/product/626637",
            "subtypes": {
                "Cosmos Normal": {"market": 0.22, "low": 0.05, "mid": 0.25, "high": 35.0, "product_id": 626637}
            },
        }

    def test_sku_catalog_has_foreign_finish(self):
        # Precondition for the bug: the per-number SKU lookup surfaces a finish
        # that belongs to a *different* product (note product_id is null).
        sku = sku_finish_subtypes(self._SET, self._NUMBER, "en")
        assert "Cosmos Holofoil" in sku
        assert sku["Cosmos Holofoil"]["product_id"] is None

    def test_catchall_entry_not_polluted(self):
        pd = _price_data_for_entry(self._own_product_entry(), "mcap", self._SET, self._NUMBER, "en")
        # Only the card's own product subtype survives — no grafted Cosmos Holofoil.
        assert set(pd["prices"]) == {"Cosmos Normal"}
        assert "Cosmos Holofoil" not in pd["prices"]
        assert pd["market"] == 0.22

    def test_non_catchall_still_backfills(self):
        # A normal set with the same shaped entry would still union SKU finishes.
        pd = _price_data_for_entry(
            {
                "market": 0.12,
                "low": 0.01,
                "mid": None,
                "high": None,
                "url": "https://tcgplayer.com/product/9124292",
                "subtypes": {"Normal": {"market": 0.12, "low": 0.01, "mid": None, "high": None, "product_id": 9124292}},
            },
            "swsh-ah",  # not a catch-all set_id
            _SET,
            "064",
            "en",
        )
        assert "Quick Ball Reverse Holofoil" in pd["prices"]

    def test_constant_in_sync_with_cardbuild_source(self):
        # Drift guard: the app-local copy must match the build-time source of truth.
        from scripts.cardbuild.set_metadata import PRODUCTID_KEYED_SET_IDS as SOURCE

        assert PRODUCTID_KEYED_SET_IDS == SOURCE


class TestMirrorFoilAsPokeball:
    """SV8a "Terastal Fest ex" labels the Poke Ball pattern reverse holo as
    "(Mirror Foil)" while the chase uses "(Master Ball Pattern)". The SKU finish
    path must resolve "(Mirror Foil)" to Poke Ball (matching the TCGCSV path) so
    the printing surfaces as its own finish instead of collapsing into base Holo.
    Roaring Moon 100/187 has both a base Holofoil and a Mirror Foil product.
    """

    _SET = "Terastal Fest ex"

    def test_subtype_names_map_to_card_fields(self):
        subtypes = sku_finish_subtypes(self._SET, "100", "ja")
        fields = CardPrices.from_tcgcsv(subtypes).model_dump(exclude_none=True)
        assert "poke_ball_holofoil" in fields
        assert "master_ball_holofoil" in fields

    def test_available_finishes_include_pokeball(self):
        finishes = get_available_finishes_for_card(self._SET, "100", language="ja")
        assert "Poke Ball Holo - Japanese" in finishes
        assert "Master Ball Holo - Japanese" in finishes

    def test_base_holofoil_price_not_masqueraded(self):
        # Before the fix the Mirror Foil (~$0.73) collapsed onto base Holofoil.
        # The base Holofoil must keep its own (~$0.15) Near-Mint price.
        subtypes = sku_finish_subtypes(self._SET, "100", "ja")
        assert subtypes["Holofoil - Japanese"]["market"] == 0.15
        assert subtypes["Poke Ball Holofoil - Japanese"]["market"] == 0.73
