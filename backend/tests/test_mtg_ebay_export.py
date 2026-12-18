"""Tests for MTG-aware eBay export (aspects, title, SKU) and MTG price fields."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models.card import (
    Card,
    CardPrices,
    EbayListingItem,
    get_tcgplayer_product_id,
    select_priced_variant,
)
from app.services.card_matching.lookups import parse_card_id_from_sku
from app.services.condition_resolution import is_managed_sku
from app.services.ebay_export import build_aspects, generate_title
from app.services.ebay_inventory_primitives import _generate_sku


def _mtg_card(**overrides) -> Card:
    prices = CardPrices.from_tcgcsv(
        {
            "Non-Foil": {"market": 0.53, "product_id": 14240},
            "Foil": {"market": 2.56, "product_id": 14240},
            "Etched": {"market": 9.99, "product_id": 55501},
        }
    )
    defaults = dict(
        id="mtg-tsp-157-en",
        name="Fury Sliver",
        name_en="Fury Sliver",
        number="157",
        collector_number_raw="157",
        set_id="tsp",
        set_name="Time Spiral",
        rarity="uncommon",
        artist="Paolo Parente",
        language="en",
        game="mtg",
        set_release_date="2006-10-06",
        tcgplayer_prices=prices,
        tcgplayer_product_id=14240,
        tcgplayer_etched_product_id=55501,
    )
    defaults.update(overrides)
    return Card(**defaults)


def _dfc_card(**overrides) -> Card:
    """A double-faced printing: two faces, one physical "Front // Back" product."""
    defaults = dict(
        id="mtg-soi-49-en",
        name="Aberrant Researcher",
        name_en="Aberrant Researcher",
        number="49",
        collector_number_raw="49",
        set_id="soi",
        set_name="Shadows over Innistrad",
        layout="transform",
        physical_name="Aberrant Researcher // Perfected Form",
        face_names=["Aberrant Researcher", "Perfected Form"],
    )
    defaults.update(overrides)
    return _mtg_card(**defaults)


class TestFinishMapping:
    def test_select_priced_variant(self):
        card = _mtg_card()
        assert select_priced_variant(card.tcgplayer_prices, "Foil").market == 2.56
        assert select_priced_variant(card.tcgplayer_prices, "Non-Foil").market == 0.53
        assert select_priced_variant(card.tcgplayer_prices, "Etched").market == 9.99

    def test_etched_product_id(self):
        card = _mtg_card()
        assert get_tcgplayer_product_id(card, "Foil") == 14240
        assert get_tcgplayer_product_id(card, "Etched") == 55501


class TestMtgAspects:
    def test_game_and_manufacturer(self):
        aspects = build_aspects(_mtg_card(), "Foil", "MTG-mtg-tsp-157-en-NM-1")
        assert aspects["Game"] == ["Magic: The Gathering"]
        assert aspects["Manufacturer"] == ["Wizards of the Coast"]
        assert aspects["Finish"] == ["Foil"]
        assert aspects["Language"] == ["English"]
        assert aspects["Rarity"] == ["Uncommon"]
        assert aspects["Card Number"] == ["157"]
        assert aspects["Set"] == ["Time Spiral"]

    def test_double_faced_card_name_aspect_names_both_faces(self):
        aspects = build_aspects(_dfc_card(), "Non-Foil")
        assert aspects["Card Name"] == ["Aberrant Researcher // Perfected Form"]

    def test_japanese_language_aspect(self):
        aspects = build_aspects(_mtg_card(language="ja"), "Non-Foil")
        assert aspects["Language"] == ["Japanese"]

    def test_pokemon_aspects_unchanged(self):
        pkmn = Card(
            id="base1-25",
            name="Pikachu",
            number="25",
            set_id="base1",
            set_name="Base Set",
            supertype="Pokémon",
            rarity="Common",
        )
        aspects = build_aspects(pkmn, "Normal")
        assert aspects["Game"] == ["Pokémon TCG"]
        assert aspects["Manufacturer"] == ["The Pokémon Company"]


class TestMtgTitle:
    def test_brand_is_mtg(self):
        title = generate_title(
            _mtg_card(),
            "Foil",
            "{name} {card_number} {finish} {set_name} {year} {rarity} {condition} {brand} TCG",
            "NM",
        )
        assert "Fury Sliver" in title
        assert "MTG" in title
        assert "Pokemon" not in title
        assert "Foil" in title

    def test_non_foil_finish_omitted(self):
        # "Non-Foil" is the base printing; it should not clutter the title.
        title = generate_title(_mtg_card(), "Non-Foil", "{name} {finish} {set_name} {brand}", "")
        assert "Non-Foil" not in title

    def test_double_faced_title_names_both_faces(self):
        title = generate_title(_dfc_card(), "Non-Foil", "{name} - {set_name}", "NM")
        assert title.startswith("Aberrant Researcher // Perfected Form")

    def test_double_faced_back_row_titles_the_same(self):
        # A back-face match is the same physical card; it must not list as
        # "Perfected Form".
        back = _dfc_card(id="mtg-soi-49-en-b", name="Perfected Form", name_en="Perfected Form")
        assert generate_title(back, "Non-Foil", "{name}", "NM") == generate_title(
            _dfc_card(), "Non-Foil", "{name}", "NM"
        )


class TestMtgSku:
    def test_generate_and_roundtrip(self):
        item = EbayListingItem(card=_mtg_card(), finish="Foil", condition="NM")
        sku = _generate_sku(item)
        assert sku.startswith("MTG-")
        assert is_managed_sku(sku)
        assert parse_card_id_from_sku(sku) == "mtg-tsp-157-en"

    def test_composite_collector_roundtrip(self):
        card = _mtg_card(id="mtg-plst-DOM-207-en", set_id="plst", number="DOM-207")
        item = EbayListingItem(card=card, finish="Non-Foil", condition="LP")
        sku = _generate_sku(item)
        assert parse_card_id_from_sku(sku) == "mtg-plst-DOM-207-en"
