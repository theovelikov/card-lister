"""Tests for app.services.title_parsing — shared title extraction utilities."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.title_parsing import (
    extract_card_number,
    extract_finish,
    extract_finish_key,
    extract_language,
    extract_pokemon_name,
    parse_condition_finish,
)

# ---------------------------------------------------------------------------
# extract_finish (Title Case — for data persistence)
# ---------------------------------------------------------------------------


class TestExtractFinish:
    def test_cosmos_reverse_holo(self):
        assert extract_finish("Cosmos Reverse Holo") == "Cosmos Reverse Holo"

    def test_poke_ball_reverse_holo(self):
        assert extract_finish("Poke Ball Reverse Holo") == "Poke Ball Reverse Holo"

    def test_master_ball_reverse_holo(self):
        assert extract_finish("Master Ball Reverse Holo") == "Master Ball Reverse Holo"

    def test_first_edition_holo(self):
        assert extract_finish("1st Edition Holo") == "1st Edition Holo"

    def test_first_edition_normal(self):
        assert extract_finish("1st Edition Normal") == "1st Edition Normal"

    def test_holofoil(self):
        assert extract_finish("Holofoil") == "Holo"

    def test_holographic(self):
        assert extract_finish("Holographic") == "Holo"

    def test_normal(self):
        assert extract_finish("Normal") == ""

    def test_bare_reverse(self):
        assert extract_finish("Card Reverse") == "Reverse Holo"

    def test_poke_ball_reverse_bare(self):
        assert extract_finish("Card Poke Ball Reverse") == "Poke Ball Reverse Holo"

    def test_cracked_ice_bare(self):
        assert extract_finish("Card Cracked Ice") == "Cracked Ice Holo"

    def test_cosmos_bare(self):
        assert extract_finish("Card Cosmos") == "Cosmos Holo"

    def test_pokeball_one_word(self):
        assert extract_finish("Card Pokeball Holo") == "Pokeball Holo"


# ---------------------------------------------------------------------------
# extract_finish_key (snake_case — for grouping/dedup)
# ---------------------------------------------------------------------------


class TestExtractFinishKey:
    def test_normal_fallback(self):
        assert extract_finish_key("Card Normal") == "normal"

    def test_poke_ball_holo(self):
        assert extract_finish_key("Pokemon Pikachu Poke Ball Holo NM") == "poke_ball_holo"

    def test_energy_symbol_reverse_holo(self):
        assert extract_finish_key("Pokemon Tynamo Energy Symbol Reverse Holo") == "energy_symbol_reverse_holo"


# ---------------------------------------------------------------------------
# parse_condition_finish
# ---------------------------------------------------------------------------


class TestParseConditionFinish:
    def test_nm_holo(self):
        assert parse_condition_finish("Pikachu - Surging Sparks (NM) Holo") == ("NM", "Holo")

    def test_lp_poke_ball(self):
        assert parse_condition_finish("- (LP) Poke Ball Holo") == ("LP", "Poke Ball Holo")

    def test_no_condition(self):
        assert parse_condition_finish("Pikachu Holo") == ("", "Holo")

    def test_no_condition_no_finish(self):
        assert parse_condition_finish("Pikachu") == ("", "")

    def test_condition_no_finish(self):
        assert parse_condition_finish("Pikachu (NM)") == ("NM", "")

    def test_invalid_condition_ignored(self):
        assert parse_condition_finish("Card (XYZ) Holo") == ("", "Holo")

    def test_new_format_nm_holo(self):
        assert parse_condition_finish("Pokemon Pikachu 025/182 Surging Sparks Rare Holo NM TCG") == ("NM", "Holo")

    def test_new_format_lp_reverse_holo(self):
        assert parse_condition_finish("Pokemon Charizard 006/165 151 Ultra Rare Reverse Holo LP TCG") == (
            "LP",
            "Reverse Holo",
        )

    def test_new_format_hp(self):
        assert parse_condition_finish("Pokemon Mewtwo 150/165 151 Rare Holo HP TCG") == ("HP", "Holo")

    def test_new_format_near_mint(self):
        assert parse_condition_finish("Pokemon Pikachu 025/182 Surging Sparks Rare Near Mint TCG") == ("NM", "")


# ---------------------------------------------------------------------------
# extract_card_number
# ---------------------------------------------------------------------------


class TestExtractCardNumber:
    def test_standard(self):
        assert extract_card_number("Pikachu 25/102 Base Set") == "025/102"

    def test_small_numbers(self):
        assert extract_card_number("Card 1/10 Set") == "001/010"

    def test_spaces_around_slash(self):
        assert extract_card_number("Card 25 / 102") == "025/102"

    def test_no_number(self):
        assert extract_card_number("Pikachu Base Set") is None

    def test_too_many_digits(self):
        assert extract_card_number("Code 12345/6789") is None


# ---------------------------------------------------------------------------
# extract_pokemon_name
# ---------------------------------------------------------------------------


class TestExtractPokemonName:
    def test_number_delimiter(self):
        assert extract_pokemon_name("Flareon 013/131 R Prismatic Evolutions") == "flareon"

    def test_energy_preserved(self):
        assert extract_pokemon_name("Darkness Energy (Mirror Holofoil)") == "darkness energy"
        assert extract_pokemon_name("Fire Energy - Pokemon GO") == "fire energy"

    def test_multi_word(self):
        assert extract_pokemon_name("Team Rocket's Diglett - Ascended Heroes (NM)") == "team rockets diglett"

    def test_punctuation(self):
        assert extract_pokemon_name("Mr. Mime - 151 (NM) Holo") == "mr mime"

    def test_leading_pokemon_stripped(self):
        """Old TCGplayer-style titles lead with the brand word — it must not
        become part of the card name or the item buckets apart from its twins."""
        assert extract_pokemon_name("Pokemon Nidoking 34/165 151 Rare Holo Near Mint or Better TCG") == "nidoking"
        # trailing "ex" is stripped as a variant word (pre-existing behavior)
        assert extract_pokemon_name("Pokemon Kangaskhan ex 115/165 151 Double Rare Holo NM TCG") == "kangaskhan"


# ---------------------------------------------------------------------------
# extract_language
# ---------------------------------------------------------------------------


class TestExtractLanguage:
    def test_japanese_bracket(self):
        assert extract_language("Nidoking - Pokemon Card 151 (NM) Holo 034/165 [JPN] Darkness") == "jpn"

    def test_chinese_bracket(self):
        assert extract_language("Koffing - 151 (NM) Reverse Holo 109/151 [CH]") == "ch"

    def test_chinese_parenthetical(self):
        assert extract_language("Koffing - 151 (Simplified Chinese) (NM) Reverse Holo 109/151") == "ch"

    def test_english_default(self):
        assert extract_language("Koffing - 151 (NM) Reverse Holo 109/165 Darkness") == ""
