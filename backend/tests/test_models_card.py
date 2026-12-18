"""Tests for app.models.card (Card, CardPrices, EbayExportSettings, SetVerification)."""

from __future__ import annotations

import json

from app.models.card import (
    Card,
    CardPrices,
    EbayExportSettings,
    SetVerification,
    finish_to_variant_key,
    finish_to_variant_keys,
    select_priced_variant,
)

# ---------- Card.from_row ----------


def test_from_row_full_data():
    row = {
        "id": "base1-25",
        "name": "Pikachu",
        "number": "25",
        "set_id": "base1",
        "set_name": "Base Set",
        "set_series": "Base",
        "set_printed_total": 102,
        "set_ptcgo_code": "BS",
        "rarity": "Common",
        "supertype": "Pokémon",
        "subtypes": json.dumps(["Basic"]),
        "hp": "60",
        "types": json.dumps(["Lightning"]),
        "artist": "Mitsuhiro Arita",
        "flavor_text": "A mouse Pokémon.",
        "evolves_from": None,
        "image_url_small": "https://images.pokemontcg.io/base1/25.png",
        "image_url_large": "https://images.pokemontcg.io/base1/25_hires.png",
        "phash": "abcdef1234567890",
        "tcgplayer_url": "https://prices.pokemontcg.io/base1/25",
        "tcgplayer_price_market": 12.50,
        "tcgplayer_price_low": 10.00,
        "tcgplayer_price_mid": 12.00,
        "tcgplayer_price_high": 15.00,
        "tcgplayer_prices_json": json.dumps(
            {
                "Normal": {"low": 10.0, "mid": 12.0, "high": 15.0, "market": 12.50},
            }
        ),
        "national_pokedex_numbers": json.dumps([25]),
        "language": "en",
        "name_en": None,
        "set_symbol_url": "https://symbols.pokemontcg.io/base1.png",
        "variant": None,
    }

    card = Card.from_row(row)
    assert card.id == "base1-25"
    assert card.name == "Pikachu"
    assert card.number == "25"
    assert card.set_id == "base1"
    assert card.set_name == "Base Set"
    assert card.set_printed_total == 102
    assert card.subtypes == ["Basic"]
    assert card.types == ["Lightning"]
    assert card.national_pokedex_numbers == [25]
    assert card.tcgplayer_prices is not None
    assert card.tcgplayer_prices.normal is not None
    assert card.tcgplayer_prices.normal.market == 12.50
    assert card.language == "en"


def test_from_row_minimal_data():
    row = {
        "id": "base1-25",
        "name": "Pikachu",
        "number": "25",
        "set_id": "base1",
        "set_name": "Base Set",
    }
    card = Card.from_row(row)
    assert card.id == "base1-25"
    assert card.subtypes is None
    assert card.types is None
    assert card.tcgplayer_prices is None
    assert card.national_pokedex_numbers is None
    assert card.language == "en"  # default


def test_from_row_malformed_prices_json():
    row = {
        "id": "base1-25",
        "name": "Pikachu",
        "number": "25",
        "set_id": "base1",
        "set_name": "Base Set",
        "tcgplayer_prices_json": "not valid json {{{",
    }
    # Should not raise, should gracefully set prices to None
    card = Card.from_row(row)
    assert card.tcgplayer_prices is None


# ---------- CardPrices.from_tcgcsv ----------


def test_from_tcgcsv_first_edition():
    raw = {
        "1st Edition Holofoil": {"low": 100.0, "mid": 200.0, "high": 400.0, "market": 250.0},
        "1st Edition Normal": {"low": 10.0, "mid": 20.0, "high": 30.0, "market": 15.0},
    }
    prices = CardPrices.from_tcgcsv(raw)
    assert prices.first_edition_holofoil is not None
    assert prices.first_edition_holofoil.market == 250.0
    assert prices.first_edition_normal is not None
    assert prices.first_edition_normal.market == 15.0


def test_from_tcgcsv_cosmo_holofoil_typo():
    """TCGPlayer uses 'Cosmo Holofoil' (no 's') in some data — maps to cosmos_holofoil."""
    raw = {
        "Cosmo Holofoil": {"low": 0.01, "mid": 0.21, "high": 19.98, "market": 0.14},
    }
    prices = CardPrices.from_tcgcsv(raw)
    assert getattr(prices, "cosmos_holofoil", None) is not None
    assert prices.cosmos_holofoil.market == 0.14


def test_from_tcgcsv_pokemon_center_finish_kept_and_resolvable():
    """A store-exclusive printing is kept as its own finish; the normal Holo
    stays the headline and 'Pokemon Center Holo' resolves to the pricier one."""
    raw = {
        "Holofoil": {"market": 2.01},
        "Pokemon Center Holofoil": {"market": 19.69},
    }
    prices = CardPrices.from_tcgcsv(raw)
    assert prices.holofoil is not None and prices.holofoil.market == 2.01
    pc = getattr(prices, "pokemon_center_holofoil", None)
    assert pc is not None and pc.market == 19.69
    assert select_priced_variant(prices, "Holo").market == 2.01
    assert select_priced_variant(prices, "Pokemon Center Holo").market == 19.69


def test_from_tcgcsv_compound_subtype_extracts_base_finish():
    """Compound subtypes like '32 Delta Normal' should map to the base finish."""
    raw = {
        "32 Delta Normal": {"low": 0.25, "mid": 0.77, "high": 4321.0, "market": 0.82},
        "32 Delta Reverse Holofoil": {"low": 0.85, "mid": 1.77, "high": 36.7, "market": 2.73},
    }
    prices = CardPrices.from_tcgcsv(raw)
    assert prices.normal is not None
    assert prices.normal.market == 0.82
    assert prices.reverse_holofoil is not None
    assert prices.reverse_holofoil.market == 2.73


def test_from_tcgcsv_standard_takes_precedence_over_compound():
    """When both standard and compound subtypes exist, standard wins."""
    raw = {
        "Normal": {"low": 1.0, "mid": 2.0, "high": 3.0, "market": 2.5},
        "32 Delta Normal": {"low": 0.25, "mid": 0.77, "high": 4321.0, "market": 0.82},
    }
    prices = CardPrices.from_tcgcsv(raw)
    assert prices.normal is not None
    assert prices.normal.market == 2.5


def test_from_tcgcsv_alpha_prefixed_variants_preserved():
    """Variant finishes with alphabetic prefixes must not collapse into base finishes."""
    raw = {
        "Normal": {"low": 0.10, "mid": 0.15, "high": 0.25, "market": 0.12},
        "Friend Ball Reverse Holofoil": {"low": 0.50, "mid": 1.0, "high": 2.0, "market": 0.80},
        "Energy Symbol Reverse Holofoil": {"low": 0.60, "mid": 1.2, "high": 2.5, "market": 0.90},
    }
    prices = CardPrices.from_tcgcsv(raw)
    assert prices.normal is not None
    assert prices.normal.market == 0.12
    assert getattr(prices, "friend_ball_reverse_holofoil", None) is not None
    assert prices.friend_ball_reverse_holofoil.market == 0.80
    assert getattr(prices, "energy_symbol_reverse_holofoil", None) is not None
    assert prices.energy_symbol_reverse_holofoil.market == 0.90


def test_from_tcgcsv_skips_non_dict_values():
    raw = {
        "Normal": {"low": 1.0, "mid": 2.0, "high": 3.0, "market": 2.5},
        "some_string": "not a dict",
        "some_number": 42,
    }
    prices = CardPrices.from_tcgcsv(raw)
    assert prices.normal is not None
    assert prices.normal.market == 2.5


def test_from_tcgcsv_japanese_suffix_maps_to_base_field():
    """'… - Japanese' subtypes resolve to the same field as their English name."""
    raw = {
        "- Japanese": {"low": 0.05, "mid": 0.1, "high": 0.2, "market": 0.09},
        "Master Ball Holofoil - Japanese": {"low": 5.0, "mid": 9.0, "high": 14.0, "market": 9.81},
        "Poke Ball Holofoil - Japanese": {"low": 0.3, "mid": 0.5, "high": 1.0, "market": 0.54},
    }
    prices = CardPrices.from_tcgcsv(raw)
    assert prices.normal is not None and prices.normal.market == 0.09
    assert getattr(prices, "master_ball_holofoil", None) is not None
    assert prices.master_ball_holofoil.market == 9.81
    assert getattr(prices, "poke_ball_holofoil", None) is not None
    assert prices.poke_ball_holofoil.market == 0.54


def test_from_tcgcsv_priced_japanese_variant_beats_empty_base_stub():
    """A price-less base stub must not mask the priced '… - Japanese' variant."""
    raw = {
        "Master Ball Holofoil": {"low": None, "mid": None, "high": None, "market": None},
        "Master Ball Holofoil - Japanese": {"low": 5.0, "mid": 9.0, "high": 14.0, "market": 9.81},
    }
    prices = CardPrices.from_tcgcsv(raw)
    assert prices.master_ball_holofoil.market == 9.81
    # Order-independent: priced base must not be downgraded by an empty suffix entry.
    reordered = CardPrices.from_tcgcsv(
        {
            "Master Ball Holofoil - Japanese": {"market": 9.81},
            "Master Ball Holofoil": {"market": None},
        }
    )
    assert reordered.master_ball_holofoil.market == 9.81


def test_from_tcgcsv_winner_inherits_product_id_from_merged_stub():
    """The '… - Japanese' price rows carry no product_id; when they win the
    merge they must inherit it from the base stub (and vice versa) so the
    TCGplayer link matches the price shown."""
    raw = {
        "Master Ball Holofoil": {"market": None, "product_id": 566712},
        "Master Ball Holofoil - Japanese": {"market": 12.99, "product_id": None},
    }
    prices = CardPrices.from_tcgcsv(raw)
    assert prices.master_ball_holofoil.market == 12.99
    assert prices.master_ball_holofoil.product_id == 566712
    # Reverse order: priced entry first, product_id arrives second.
    reordered = CardPrices.from_tcgcsv(
        {
            "Master Ball Holofoil - Japanese": {"market": 12.99, "product_id": None},
            "Master Ball Holofoil": {"market": None, "product_id": 566712},
        }
    )
    assert reordered.master_ball_holofoil.market == 12.99
    assert reordered.master_ball_holofoil.product_id == 566712


# ---------- finish_to_variant_key ----------


def test_finish_to_variant_one_word_ball_names():
    """One-word "Pokeball"/"Masterball" titles must map to the spaced price fields."""
    assert finish_to_variant_key("Pokeball Holo") == "poke_ball_holofoil"
    assert finish_to_variant_key("Pokeball Reverse Holo") == "poke_ball_reverse_holofoil"
    assert finish_to_variant_key("Masterball Holo") == "master_ball_holofoil"
    assert finish_to_variant_key("Masterball Reverse Holo") == "master_ball_reverse_holofoil"
    # Spaced forms still resolve identically.
    assert finish_to_variant_key("Poke Ball Holo") == "poke_ball_holofoil"
    assert finish_to_variant_key("Master Ball Holo") == "master_ball_holofoil"


def test_finish_to_variant_strips_stray_number_prefix():
    """eBay aspects sometimes prepend the card number to the finish."""
    assert finish_to_variant_key("036 Reverse Holo") == "reverse_holofoil"
    assert finish_to_variant_key("111 Normal") == "normal"
    assert finish_to_variant_key("19 Reverse Holo") == "reverse_holofoil"
    # "1st Edition …" must NOT be treated as a number prefix.
    assert finish_to_variant_key("1st Edition Holo") == "first_edition_holofoil"


def test_finish_to_variant_cosmo_typo():
    """TCGplayer's 'Cosmo' (missing trailing 's') maps to the cosmos field."""
    assert finish_to_variant_key("Cosmo Holo") == "cosmos_holofoil"
    assert finish_to_variant_key("Cosmo Foil Holo") == "cosmos_holofoil"
    # Correctly-spelled 'Cosmos' is unaffected.
    assert finish_to_variant_key("Cosmos Holo") == "cosmos_holofoil"


def test_finish_to_variant_collapses_doubled_holo():
    """Malformed finish strings with a doubled 'Holo' must still resolve."""
    assert finish_to_variant_key("Cracked Ice Holo Holo") == "cracked_ice_holofoil"
    assert finish_to_variant_key("Cosmos Holo Holo") == "cosmos_holofoil"


def test_finish_to_variant_keys_foil_pattern_fallbacks():
    """Foil-pattern finishes fall back to the reverse holofoil they're printed on."""
    assert finish_to_variant_keys("Cosmos Holo") == ["cosmos_holofoil", "reverse_holofoil", "holofoil"]
    assert finish_to_variant_keys("Cracked Ice Holo") == ["cracked_ice_holofoil", "reverse_holofoil", "holofoil"]
    assert finish_to_variant_keys("Cosmos Reverse Holo") == ["cosmos_reverse_holofoil", "reverse_holofoil"]
    # Type-energy reverse holos resolve to the generic Energy Symbol pattern.
    assert finish_to_variant_keys("Fighting Energy Reverse Holo") == [
        "fighting_energy_reverse_holofoil",
        "energy_symbol_reverse_holofoil",
        "reverse_holofoil",
    ]
    # Distinct premium patterns (ball variants) get NO reverse-holo fallback.
    assert finish_to_variant_keys("Poke Ball Holo") == ["poke_ball_holofoil"]
    assert finish_to_variant_keys("Holo") == ["holofoil"]


# ---------- EbayExportSettings defaults ----------


def test_ebay_export_settings_defaults():
    settings = EbayExportSettings()
    assert settings.shipping_type == "Flat"
    assert settings.shipping_service == "USPSFirstClass"
    assert settings.shipping_cost == 1.00
    assert settings.returns_accepted is True
    assert settings.returns_within_days == 30
    assert settings.default_condition == "NM"
    assert settings.default_condition_id == 4000
    assert settings.pricing_rule == "market"
    assert settings.pricing_adjustment == 0.0
    assert settings.floor_price == 0.99
    assert settings.fulfillment_policy_id is None
    assert settings.payment_policy_id is None
    assert settings.return_policy_id is None


# ---------- SetVerification defaults ----------


def test_set_verification_defaults():
    sv = SetVerification()
    assert sv.ocr_number is None
    assert sv.ocr_total is None
    assert sv.expected_number == ""
    assert sv.expected_total is None
    assert sv.number_matches is None
    assert sv.total_matches is None
    assert sv.verified is True
