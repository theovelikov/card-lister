"""Tests for price_audit card matching, finish detection, and variant price lookup."""

import json
import sqlite3

import pytest

from app.models.card import EbayExportSettings
from app.services.cache_store import JsonCacheFile
from app.services.card_matching import (
    _fallback_by_set_id,
    _match_card_fallback,
    _match_card_from_aspects,
    _match_card_from_title,
    _match_card_from_title_alias,
    _match_card_from_title_name_set,
    _pick_card_by_variant,
    _pick_card_for_language,
    match_listing_to_card,
)
from app.services.condition_resolution import actual_condition, title_condition_verdict
from app.services.ebay_pricing import EbayPriceResult
from app.services.grading import parse_grading
from app.services.price_audit import (
    _build_graded_query,
    _get_variant_market_price,
    _graded_cache_key,
    compute_target_price,
    remove_items_from_cache,
    run_price_audit,
)
from app.services.store_exclusive import is_store_exclusive_url, store_name_from_url
from app.services.title_parsing import extract_finish


class TestComputeTargetPrice:
    """Target price must be driven by the Settings page pricing config, not
    hardcoded constants."""

    def test_uses_configured_adjustment_and_rounding(self):
        s = EbayExportSettings(pricing_adjustment=1.31, round_to_99=True)
        # floor(5.00 + 1.31) + 0.99 = 6.99 (matches the legacy hardcoded result)
        assert compute_target_price(5.00, s) == 6.99

    def test_different_adjustment(self):
        s = EbayExportSettings(pricing_adjustment=0.50, round_to_99=True)
        assert compute_target_price(5.00, s) == 5.99

    def test_round_to_99_disabled(self):
        s = EbayExportSettings(pricing_adjustment=2.00, round_to_99=False)
        assert compute_target_price(5.00, s) == 7.00

    def test_zero_adjustment_default(self):
        s = EbayExportSettings()  # pricing_adjustment=0.0, round_to_99=True
        assert compute_target_price(5.00, s) == 5.99

    def test_floor_applied_for_cheap_cards(self):
        s = EbayExportSettings(pricing_adjustment=0.0, floor_price=0.99, round_to_99=True)
        assert compute_target_price(0.10, s) == 0.99

    def test_floor_applied_after_discount(self):
        s = EbayExportSettings(pricing_adjustment=-2.0, floor_price=3.0, round_to_99=False)
        assert compute_target_price(3.67, s) == 3.00


class TestConditionVerdict:
    """eBay's CCG descriptor collapses HP and DMG onto Poor (400017), so a DMG card reads
    back as HP. The inventory DB is authoritative; the descriptor alone must not flag HP↔DMG."""

    def test_dmg_card_not_flagged_when_inventory_says_dmg(self):
        # The regression from the screenshot: title (DMG), descriptor decoded to HP,
        # inventory DB has the real condition DMG. Must NOT be a mismatch.
        item = {"item_id": "1", "resolved_condition": "HP"}
        inv = {"1": {"condition": "DMG"}}
        assert title_condition_verdict("DMG", item, inv) is True
        assert actual_condition(item, inv) == "DMG"

    def test_wrong_title_still_flagged_against_inventory(self):
        # Title wrongly says HP but the card is really DMG — inventory disambiguates, so flag it.
        item = {"item_id": "1", "resolved_condition": "HP"}
        inv = {"1": {"condition": "DMG"}}
        assert title_condition_verdict("HP", item, inv) is False
        assert actual_condition(item, inv) == "DMG"

    def test_descriptor_only_hp_dmg_is_unknowable(self):
        # No inventory record — descriptor says HP, title says DMG. Can't tell them apart → None.
        item = {"item_id": "1", "resolved_condition": "HP"}
        assert title_condition_verdict("DMG", item, {}) is None

    def test_descriptor_only_real_mismatch_still_flagged(self):
        # No inventory record, but NM vs HP is a genuine, distinguishable mismatch → flag.
        item = {"item_id": "1", "resolved_condition": "HP"}
        assert title_condition_verdict("NM", item, {}) is False

    def test_no_signal_returns_none(self):
        assert title_condition_verdict("DMG", {"item_id": "1"}, {}) is None


def _insert_card(
    conn, *, id, number, set_id, set_name, language="ja", name="", name_en="", market=None, prices_json=None
):
    conn.execute(
        "INSERT INTO cards (id, name, number, set_id, set_name, language, name_en, "
        "tcgplayer_price_market, tcgplayer_prices_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (id, name, number, set_id, set_name, language, name_en, market, prices_json),
    )


def _set_names(conn):
    rows = conn.execute("SELECT DISTINCT set_name FROM cards ORDER BY LENGTH(set_name) DESC").fetchall()
    return [r["set_name"] for r in rows]


# ---------------------------------------------------------------------------
# _fallback_by_set_id
# ---------------------------------------------------------------------------


class TestFallbackBySetId:
    def test_returns_none_when_no_set(self, mem_db):
        result = _fallback_by_set_id(
            "69",
            "069",
            "Nonexistent Set",
            "Some title Japanese",
            mem_db,
        )
        assert result is None

    def test_prefers_japanese_card(self, mem_db):
        _insert_card(mem_db, id="sv9-69", number="69", set_id="SV9", set_name="Journey Together", language="en")
        _insert_card(mem_db, id="ja-SV9-069", number="069", set_id="SV9", set_name="Journey Together", language="ja")
        _insert_card(mem_db, id="ja-SV9-111", number="111", set_id="SV9", set_name="Battle Partners", language="ja")
        mem_db.commit()

        result = _fallback_by_set_id(
            "69",
            "069",
            "Battle Partners",
            "Something 069/100 Battle Partners Japanese",
            mem_db,
        )
        assert result == "ja-SV9-069"

    def test_prefers_english_card(self, mem_db):
        _insert_card(mem_db, id="sv9-69", number="69", set_id="SV9", set_name="Journey Together", language="en")
        _insert_card(mem_db, id="ja-SV9-069", number="069", set_id="SV9", set_name="Journey Together", language="ja")
        _insert_card(mem_db, id="ja-SV9-111", number="111", set_id="SV9", set_name="Battle Partners", language="ja")
        mem_db.commit()

        result = _fallback_by_set_id(
            "69",
            "069",
            "Battle Partners",
            "Something 069/100 Battle Partners NM",
            mem_db,
        )
        assert result == "sv9-69"


# ---------------------------------------------------------------------------
# _match_card_from_title — set_id fallback
# ---------------------------------------------------------------------------


class TestMatchCardFromTitle:
    def test_japanese_split_set_matches_correct_card(self, mem_db):
        _insert_card(
            mem_db,
            id="ja-SV9-069",
            number="069",
            set_id="SV9",
            set_name="Journey Together",
            name="ホップのザシアンex",
            name_en="Hop's Zacian ex",
            market=0.24,
        )
        _insert_card(
            mem_db,
            id="ja-SV9-111",
            number="111",
            set_id="SV9",
            set_name="Battle Partners",
            name="ホップのザシアンex",
            name_en="Hop's Zacian ex",
            market=2.36,
        )
        mem_db.commit()

        title = "Hop's Zacian EX 069/100 Double Rare Battle Partners Pokemon Japanese Near Mint"
        card_id, _finish = _match_card_from_title(title, _set_names(mem_db), mem_db)
        assert card_id == "ja-SV9-069"

    def test_direct_set_name_match_still_works(self, mem_db):
        _insert_card(
            mem_db,
            id="sv6-129",
            number="129",
            set_id="sv6",
            set_name="Twilight Masquerade",
            language="en",
            name="Drakloak",
            name_en="Drakloak",
            market=0.10,
        )
        mem_db.commit()

        title = "Drakloak 129/167 C Twilight Masquerade Pokemon Reverse Holo Near Mint"
        card_id, _finish = _match_card_from_title(title, _set_names(mem_db), mem_db)
        assert card_id == "sv6-129"


# ---------------------------------------------------------------------------
# _match_card_from_title_alias — number extraction + verification
# ---------------------------------------------------------------------------


class TestMatchCardFromTitleAlias:
    def test_extracts_number_from_slash_format(self, mem_db):
        _insert_card(
            mem_db,
            id="ja-SV9-069",
            number="069",
            set_id="SV9",
            set_name="Journey Together",
            name="ホップのザシアンex",
            name_en="Hop's Zacian ex",
            market=0.24,
        )
        _insert_card(
            mem_db,
            id="ja-SV9-111",
            number="111",
            set_id="SV9",
            set_name="Battle Partners",
            name="",
            name_en="Hop's Zacian ex",
            market=2.36,
        )
        mem_db.commit()

        title = "Hop's Zacian EX 069/100 Double Rare Battle Partners Pokemon Japanese Near Mint"
        card_id, _finish = _match_card_from_title_alias(title, mem_db)
        assert card_id == "ja-SV9-069"

    def test_rejects_wrong_number_name_match(self, mem_db):
        """Name-based match should be rejected when card number from title
        doesn't match the matched card's number."""
        _insert_card(
            mem_db,
            id="ja-SV9-111",
            number="111",
            set_id="SV9",
            set_name="Battle Partners",
            name="",
            name_en="Hop's Zacian ex",
            market=2.36,
        )
        mem_db.commit()

        title = "Hop's Zacian EX 069/100 Double Rare Battle Partners Pokemon Japanese Near Mint"
        card_id, _finish = _match_card_from_title_alias(title, mem_db)
        # Without the correct card in DB, should return None rather than wrong card
        assert card_id is None

    def test_name_match_without_number_still_works(self, mem_db):
        """When title has no card number, name-based matching should still work."""
        _insert_card(
            mem_db,
            id="ja-SV9-111",
            number="111",
            set_id="SV9",
            set_name="Battle Partners",
            name="",
            name_en="Hop's Zacian ex",
            market=2.36,
        )
        mem_db.commit()

        title = "Hop's Zacian EX Battle Partners Pokemon Japanese Near Mint"
        card_id, _finish = _match_card_from_title_alias(title, mem_db)
        assert card_id == "ja-SV9-111"

    def test_rejects_wrong_card_name_via_fallback(self, mem_db):
        """_fallback_by_set_id should not return a card whose name doesn't match."""
        _insert_card(
            mem_db,
            id="svp-88",
            number="88",
            set_id="svp",
            set_name="Scarlet & Violet Black Star Promos",
            language="en",
            name="Pikachu",
            name_en="Pikachu",
        )
        mem_db.commit()

        title = "Scrafty COSMOS HOLO 88 P Scarlet & Violet Pokemon Near Mint"
        card_id, _finish = _match_card_from_title_alias(title, mem_db)
        assert card_id is None


# ---------------------------------------------------------------------------
# Finish detection — extract_finish covers all ball/stamp types
# ---------------------------------------------------------------------------


class TestFinishDetection:
    @pytest.mark.parametrize(
        "text, expected",
        [
            ("(NM) Love Ball Reverse Holo 140", "Love Ball Reverse Holo"),
            ("(NM) Friend Ball Reverse Holo 50", "Friend Ball Reverse Holo"),
            ("(NM) Quick Ball Reverse Holo 90", "Quick Ball Reverse Holo"),
            ("(NM) Dusk Ball Reverse Holo 120", "Dusk Ball Reverse Holo"),
            ("(NM) Team Rocket Reverse Holo 60", "Team Rocket Reverse Holo"),
            ("(NM) Cosmos Holo", "Cosmos Holo"),
            ("White Flare Stamped Holo", "White Flare Stamped Holo"),
        ],
    )
    def test_extract_finish(self, text, expected):
        assert extract_finish(text) == expected


# ---------------------------------------------------------------------------
# Variant price lookup — end-to-end pipeline
# ---------------------------------------------------------------------------


class TestVariantPriceLookup:
    def _prices_json(self, variants: dict) -> str:
        return json.dumps(variants)

    def test_energy_symbol_variant_found(self):
        pj = self._prices_json(
            {
                "Normal": {"market": 0.08},
                "Energy Symbol Reverse Holofoil": {"market": 0.18, "product_id": 677075},
            }
        )
        market, pid = _get_variant_market_price(0.08, pj, "Energy Symbol Reverse Holo")
        assert market == 0.18
        assert pid == 677075

    def test_love_ball_variant_found(self):
        pj = self._prices_json(
            {
                "Holofoil": {"market": 0.09},
                "Love Ball Reverse Holofoil": {"market": 0.32, "product_id": 676916},
            }
        )
        market, pid = _get_variant_market_price(0.09, pj, "Love Ball Reverse Holo")
        assert market == 0.32
        assert pid == 676916

    def test_fallback_when_variant_missing(self):
        pj = self._prices_json(
            {
                "Normal": {"market": 0.08},
            }
        )
        market, pid = _get_variant_market_price(0.08, pj, "Energy Symbol Reverse Holo")
        assert market == 0.08
        assert pid is None

    def test_generic_reverse_holo_does_not_match_ball_variant(self):
        """When card only has ball-specific variants, generic 'Reverse Holo'
        should fall back to card-level price, not accidentally match."""
        pj = self._prices_json(
            {
                "Quick Ball Reverse Holofoil": {"market": 0.19},
                "Energy Symbol Reverse Holofoil": {"market": 0.18},
            }
        )
        market, _pid = _get_variant_market_price(0.08, pj, "Reverse Holo")
        assert market == 0.08

    def test_one_word_pokeball_finish_matches_variant(self):
        """One-word 'Pokeball Holo' (as written in titles) must hit the
        poke_ball_holofoil variant, not fall back to the base price."""
        pj = self._prices_json(
            {
                "Normal": {"market": 0.14},
                "Poke Ball Holofoil": {"market": 1.44, "product_id": 610590},
            }
        )
        market, pid = _get_variant_market_price(0.14, pj, "Pokeball Holo")
        assert market == 1.44
        assert pid == 610590

    def test_japanese_suffix_variant_found(self):
        """Japanese cards keep their price under a '… - Japanese' subtype while
        the bare base finish is an empty stub; the lookup must use the price."""
        pj = self._prices_json(
            {
                "Normal": {"market": 0.10},
                "Master Ball Holofoil": {"market": None},
                "Master Ball Holofoil - Japanese": {"market": 9.81, "product_id": 566603},
            }
        )
        market, pid = _get_variant_market_price(0.10, pj, "Master Ball Holo")
        assert market == 9.81
        assert pid == 566603

    def test_cosmos_holo_falls_back_to_reverse_holofoil(self):
        """Cosmos Holo on a common/uncommon (no distinct cosmos product) is the
        cosmos-patterned reverse holofoil, not the cheap Normal."""
        pj = self._prices_json(
            {
                "Normal": {"market": 0.18},
                "Reverse Holofoil": {"market": 0.30, "product_id": 111},
            }
        )
        market, pid = _get_variant_market_price(0.18, pj, "Cosmos Holo")
        assert market == 0.30
        assert pid == 111

    def test_cracked_ice_holo_falls_back_to_reverse_holofoil(self):
        """Cracked Ice Holo (B&W reverse foil pattern) -> reverse holofoil."""
        pj = self._prices_json(
            {
                "Normal": {"market": 0.36},
                "Reverse Holofoil": {"market": 1.96},
            }
        )
        market, _pid = _get_variant_market_price(0.36, pj, "Cracked Ice Holo")
        assert market == 1.96

    def test_cosmos_holo_prefers_distinct_cosmos_product(self):
        """When a real Cosmos Holofoil product exists, use it (no fallback)."""
        pj = self._prices_json(
            {
                "Reverse Holofoil": {"market": 0.30},
                "Cosmos Holofoil": {"market": 3.50},
            }
        )
        market, _pid = _get_variant_market_price(0.10, pj, "Cosmos Holo")
        assert market == 3.50

    def test_type_energy_reverse_falls_back_to_energy_symbol(self):
        """A '{Type} Energy Reverse Holo' is priced under the generic Energy
        Symbol Reverse Holofoil subtype."""
        pj = self._prices_json(
            {
                "Normal": {"market": 0.07},
                "Energy Symbol Reverse Holofoil": {"market": 0.18, "product_id": 222},
            }
        )
        market, pid = _get_variant_market_price(0.07, pj, "Fighting Energy Reverse Holo")
        assert market == 0.18
        assert pid == 222


# ---------------------------------------------------------------------------
# Title-name-set matching — finish detection for Ascended Heroes
# ---------------------------------------------------------------------------


class TestTitleNameSetFinish:
    def test_detects_energy_symbol_finish(self, mem_db):
        _insert_card(
            mem_db,
            id="me2pt5-103",
            number="103",
            set_id="me2pt5",
            set_name="Ascended Heroes",
            language="en",
            name="Meditite",
            name_en="Meditite",
            market=0.08,
        )
        mem_db.commit()

        title = "Meditite - Ascended Heroes (NM) Energy Symbol Reverse Holo 70"
        card_id, finish = _match_card_from_title_name_set(title, mem_db)
        assert card_id == "me2pt5-103"
        assert finish == "Energy Symbol Reverse Holo"

    def test_sm_base_set_alias(self, mem_db):
        _insert_card(
            mem_db,
            id="sm1-28",
            number="28",
            set_id="sm1",
            set_name="Sun & Moon",
            language="en",
            name="Psyduck",
            name_en="Psyduck",
            market=0.15,
        )
        mem_db.commit()

        title = "Psyduck - SM Base Set (NM) Reverse Holo 28/149"
        card_id, _finish = _match_card_from_title_name_set(title, mem_db)
        assert card_id == "sm1-28"


# ---------------------------------------------------------------------------
# SV 151 alias — "Scarlet & Violet 151" must match set "151", not "Scarlet & Violet"
# ---------------------------------------------------------------------------


class TestSV151Alias:
    def _setup_sv_and_151(self, mem_db):
        _insert_card(
            mem_db,
            id="sv1-79",
            number="79",
            set_id="sv1",
            set_name="Scarlet & Violet",
            language="en",
            name="Kilowattrel",
            name_en="Kilowattrel",
        )
        _insert_card(
            mem_db,
            id="sv3pt5-79",
            number="79",
            set_id="sv3pt5",
            set_name="151",
            language="en",
            name="Slowpoke",
            name_en="Slowpoke",
        )
        _insert_card(
            mem_db,
            id="sv1-96",
            number="96",
            set_id="sv1",
            set_name="Scarlet & Violet",
            language="en",
            name="Klefki",
            name_en="Klefki",
        )
        _insert_card(
            mem_db,
            id="sv3pt5-96",
            number="96",
            set_id="sv3pt5",
            set_name="151",
            language="en",
            name="Drowzee",
            name_en="Drowzee",
        )
        _insert_card(
            mem_db,
            id="sv1-114",
            number="114",
            set_id="sv1",
            set_name="Scarlet & Violet",
            language="en",
            name="Lucario",
            name_en="Lucario",
        )
        _insert_card(
            mem_db,
            id="sv3pt5-114",
            number="114",
            set_id="sv3pt5",
            set_name="151",
            language="en",
            name="Tangela",
            name_en="Tangela",
        )
        mem_db.commit()

    def test_slowpoke_matches_151_not_base(self, mem_db):
        self._setup_sv_and_151(mem_db)
        title = "Slowpoke Common SV: Scarlet & Violet 151 079/165 NM REVERSE HOLO"
        card_id, _finish = _match_card_from_title(title, _set_names(mem_db), mem_db)
        assert card_id == "sv3pt5-79"

    def test_base_set_still_matches_without_151(self, mem_db):
        self._setup_sv_and_151(mem_db)
        title = "Kilowattrel 079/198 Scarlet & Violet Pokemon Reverse Holo NM"
        card_id, _finish = _match_card_from_title(title, _set_names(mem_db), mem_db)
        assert card_id == "sv1-79"


# ---------------------------------------------------------------------------
# Fallback name validation — number-only matching must verify card name
# ---------------------------------------------------------------------------


class TestFallbackNameValidation:
    def test_rejects_wrong_name_match(self, mem_db):
        """58/132 should NOT match Lampent in CP4 when title says Ralts."""
        _insert_card(
            mem_db,
            id="ja-CP4-58",
            number="58",
            set_id="CP4",
            set_name="EX x MEGA x BREAK Champion Pack",
            name="",
            name_en="Lampent",
        )
        for i in range(130, 136):
            _insert_card(
                mem_db,
                id=f"ja-CP4-{i}",
                number=str(i),
                set_id="CP4",
                set_name="EX x MEGA x BREAK Champion Pack",
                name="",
                name_en=f"Card{i}",
            )
        mem_db.commit()

        title = "Pokemon Ralts 058/132 Miscellaneous Cards & Products Common Cosmos Holo NM TCG"
        card_id, _finish = _match_card_fallback(title, mem_db)
        assert card_id is None

    def test_accepts_correct_name_match(self, mem_db):
        """58/132 SHOULD match Lampent when title also says Lampent."""
        _insert_card(
            mem_db,
            id="ja-CP4-58",
            number="58",
            set_id="CP4",
            set_name="EX x MEGA x BREAK Champion Pack",
            name="",
            name_en="Lampent",
        )
        for i in range(130, 136):
            _insert_card(
                mem_db,
                id=f"ja-CP4-{i}",
                number=str(i),
                set_id="CP4",
                set_name="EX x MEGA x BREAK Champion Pack",
                name="",
                name_en=f"Card{i}",
            )
        mem_db.commit()

        title = "Pokemon Lampent 058/132 Something Common NM TCG"
        card_id, _finish = _match_card_fallback(title, mem_db)
        assert card_id == "ja-CP4-58"


# ---------------------------------------------------------------------------
# Bare number matching — titles without N/N format
# ---------------------------------------------------------------------------


class TestBareNumberMatching:
    def test_bare_number_before_set_name(self, mem_db):
        """'Pokemon Houndoom 34 Trick or Trade BOOster Bundle 2023' should match."""
        _insert_card(
            mem_db,
            id="ttbb23-34",
            number="34",
            set_id="ttbb23",
            set_name="Trick or Trade BOOster Bundle 2023",
            language="en",
            name="Houndoom",
            name_en="Houndoom",
        )
        mem_db.commit()

        title = "Pokemon Houndoom 34 Trick or Trade BOOster Bundle 2023 Common Holo NM TCG"
        card_id, _finish = _match_card_from_title(title, _set_names(mem_db), mem_db)
        assert card_id == "ttbb23-34"


# ---------------------------------------------------------------------------
# Pokemon prefix stripping — alias matcher
# ---------------------------------------------------------------------------


class TestPokemonPrefixStripping:
    def test_strips_pokemon_prefix_for_alias_match(self, mem_db):
        _insert_card(
            mem_db,
            id="ttbb23-26",
            number="26",
            set_id="ttbb23",
            set_name="Trick or Trade BOOster Bundle 2023",
            language="en",
            name="Chandelure",
            name_en="Chandelure",
        )
        mem_db.commit()

        title = "Pokemon Chandelure 26 Trick or Trade BOOster 2023 Holo Rare NM TCG"
        card_id, _finish = _match_card_from_title_alias(title, mem_db)
        assert card_id == "ttbb23-26"

    def test_non_pokemon_prefix_unaffected(self, mem_db):
        _insert_card(
            mem_db,
            id="ttbb23-80",
            number="80",
            set_id="ttbb23",
            set_name="Trick or Trade BOOster Bundle 2023",
            language="en",
            name="Marshadow",
            name_en="Marshadow",
        )
        mem_db.commit()

        title = "Marshadow 80 Trick or Trade BOOster 2023 Holo Rare Holo NM TCG"
        card_id, _finish = _match_card_from_title_alias(title, mem_db)
        assert card_id == "ttbb23-80"


# ---------------------------------------------------------------------------
# Finish precedence — a specific title finish overrides a stale eBay aspect
# ---------------------------------------------------------------------------


class TestFinishPrecedence:
    def test_specific_title_finish_overrides_conflicting_aspect(self, mem_db):
        """The stored eBay 'Finish' aspect is frequently stale/wrong; a specific
        finish written in the title must win (Master Ball, not Poke Ball)."""
        _insert_card(
            mem_db,
            id="ja-SV2a-057",
            number="057",
            set_id="SV2a",
            set_name="Pokemon Card 151",
            language="ja",
            name="オコリザル",
            name_en="Primeape",
            market=0.10,
        )
        mem_db.commit()

        item = {
            "title": "Primeape - Pokemon Card 151 (NM) Master Ball Holo 057/165 [JPN]",
            "aspects": {"Finish": "Poke Ball Holo"},
        }
        card_id, _method, finish = match_listing_to_card(item, mem_db, _set_names(mem_db), {}, {})
        assert card_id == "ja-SV2a-057"
        assert finish == "Master Ball Holo"

    def test_aspect_kept_when_title_finish_generic(self, mem_db):
        """When the title yields only a generic finish, keep the more specific
        stored aspect (no regression)."""
        _insert_card(
            mem_db,
            id="ja-SV2a-058",
            number="058",
            set_id="SV2a",
            set_name="Pokemon Card 151",
            language="ja",
            name="ケンタロス",
            name_en="Tauros",
            market=0.10,
        )
        mem_db.commit()

        item = {
            "title": "Tauros - Pokemon Card 151 (NM) Holo 058/165 [JPN]",
            "aspects": {"Finish": "Master Ball Holo"},
        }
        _card_id, _method, finish = match_listing_to_card(item, mem_db, _set_names(mem_db), {}, {})
        assert finish == "Master Ball Holo"


# ---------------------------------------------------------------------------
# Graded comp pricing — run_price_audit must price slabs from eBay Browse active
# listings (the grade-specific asking floor, with a conservative haircut), never
# from the raw TCGplayer price, and protect them when listings are thin.
# ---------------------------------------------------------------------------


def _make_lookup(active_floor, active_count, call_log=None):
    async def _stub(q):
        if call_log is not None:
            call_log.append(q)
        return EbayPriceResult(
            q=q,
            active_floor=active_floor,
            active_listings=active_count,
            active_median=active_floor,
            search_url=f"https://ebay/search?q={q}",
        )

    return _stub


def _patch_audit(monkeypatch, tmp_path, *, items, conn, lookup, match=(None, "unmatched", "")):
    # Patch each name on the submodule that actually uses it.
    from app.services.price_audit import audit, graded, store

    monkeypatch.setattr(audit, "load_cache", lambda: {"items": items})
    monkeypatch.setattr(audit, "get_connection", lambda: conn)
    monkeypatch.setattr(audit, "_build_inventory_lookup", dict)
    monkeypatch.setattr(audit, "_build_set_name_list", lambda c: [])
    monkeypatch.setattr(audit, "_build_ptcgo_lookup", lambda c: {})
    monkeypatch.setattr(audit, "enrich_cards", lambda ids, force=False: None)
    monkeypatch.setattr(audit, "match_listing_to_card", lambda *a, **k: match)
    monkeypatch.setattr(graded, "lookup_ebay_prices", lookup)
    monkeypatch.setattr(audit, "_load_pricing_settings", lambda: EbayExportSettings(round_to_99=False))
    monkeypatch.setattr(store, "_CACHE_FILE", JsonCacheFile(tmp_path / "audit.json"))
    monkeypatch.setattr(store, "_HIDDEN_FILE", JsonCacheFile(tmp_path / "hidden.json"))
    monkeypatch.setattr(graded, "_GRADED_PRICE_CACHE_FILE", JsonCacheFile(tmp_path / "graded.json"))
    return audit


def _mem_conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    return conn


class TestGradedCompPricing:
    def test_priced_from_comps(self, monkeypatch, tmp_path):
        item = {
            "item_id": "g1",
            "title": "Mew 25th Anniversary Collection #002 PSA 10",
            "condition_id": 2750,
            "price": 245.99,
        }
        _patch_audit(monkeypatch, tmp_path, items=[item], conn=_mem_conn(), lookup=_make_lookup(240.0, 6))

        result = run_price_audit()
        row = result["items"][0]
        assert row["is_graded"] is True
        assert row["price_source"] == "ebay_graded_active"
        assert row["grading"] == {"company": "PSA", "grade": "10"}
        assert row["condition"] == "Graded"
        assert row["market_price"] == 216.0  # 240.00 active floor * 0.90 haircut
        assert row["target_price"] == 216.0  # round_to_99 off, zero adjustment
        assert row["direction"] == "overpriced"  # 245.99 listed vs 216.00 target
        assert result["total_graded"] == 1

    def test_protect_only_when_no_comps(self, monkeypatch, tmp_path):
        item = {"item_id": "g2", "title": "Charizard PSA 9", "condition_id": 2750, "price": 99.99}
        _patch_audit(monkeypatch, tmp_path, items=[item], conn=_mem_conn(), lookup=_make_lookup(None, 0))

        row = run_price_audit()["items"][0]
        assert row["is_graded"] is True
        assert row["direction"] == "graded_unpriced"
        assert row["market_price"] is None
        assert row["target_price"] is None
        assert row["needs_update"] is False

    def test_protect_only_when_too_few_comps(self, monkeypatch, tmp_path):
        item = {"item_id": "g3", "title": "Blastoise PSA 8", "condition_id": 2750, "price": 50.0}
        _patch_audit(monkeypatch, tmp_path, items=[item], conn=_mem_conn(), lookup=_make_lookup(120.0, 2))

        result = run_price_audit()
        row = result["items"][0]
        assert row["direction"] == "graded_unpriced"
        assert row["target_price"] is None
        assert result["total_graded_unpriced"] == 1

    def test_graded_item_matching_raw_card_not_raw_priced(self, monkeypatch, tmp_path):
        """A slab that also matches a raw card must be priced from comps, not raw."""
        conn = _mem_conn()
        conn.execute(
            "CREATE TABLE cards (id TEXT PRIMARY KEY, name TEXT, set_name TEXT, "
            "tcgplayer_url TEXT, tcgplayer_price_market REAL, tcgplayer_prices_json TEXT)"
        )
        conn.execute(
            "INSERT INTO cards VALUES (?,?,?,?,?,?)",
            ("c1", "Mew", "25th Anniversary Collection", None, 6.03, None),
        )
        conn.commit()
        item = {"item_id": "g4", "title": "Mew #002 PSA 10", "condition_id": 2750, "price": 245.99}
        _patch_audit(
            monkeypatch,
            tmp_path,
            items=[item],
            conn=conn,
            lookup=_make_lookup(240.0, 6),
            match=("c1", "title", "Normal"),
        )

        row = run_price_audit()["items"][0]
        assert row["price_source"] == "ebay_graded_active"
        assert row["market_price"] == 216.0  # 240.00 active floor * 0.90, NOT the raw 6.03
        assert row["card_id"] == "c1"
        assert row["card_name"] == "Mew"

    def test_warm_cache_skips_lookup(self, monkeypatch, tmp_path):
        item = {"item_id": "g5", "title": "Umbreon VMAX PSA 10", "condition_id": 2750, "price": 500.0}
        call_log = []
        _patch_audit(monkeypatch, tmp_path, items=[item], conn=_mem_conn(), lookup=_make_lookup(480.0, 9, call_log))
        # Pre-seed a fresh cache entry for this item's key.
        grading = parse_grading(item)
        query = _build_graded_query(item, grading, None)
        key = _graded_cache_key(None, grading, query)
        import time as _time

        (tmp_path / "graded.json").write_text(
            json.dumps(
                {
                    key: {
                        "active_floor": 480.0,
                        "active_count": 9,
                        "active_median": 480.0,
                        "search_url": "",
                        "fetched_at": _time.time(),
                    }
                }
            )
        )

        row = run_price_audit()["items"][0]
        assert row["market_price"] == 432.0  # 480.00 cached floor * 0.90
        assert call_log == []  # served from cache, no eBay call

    def test_skip_graded_scan_skips_comp_fetch_and_cache_write(self, monkeypatch, tmp_path):
        """The daily auto-updater's scan must not hit eBay for graded comps
        (stale slabs fall out as graded_unpriced) and must not clobber the
        UI's cached full audit — while still refreshing TCG prices."""
        item = {"item_id": "g6", "title": "Gengar VMAX PSA 10", "condition_id": 2750, "price": 300.0}
        call_log = []
        audit_mod = _patch_audit(
            monkeypatch, tmp_path, items=[item], conn=_mem_conn(), lookup=_make_lookup(280.0, 8, call_log)
        )
        enriched = []
        monkeypatch.setattr(audit_mod, "enrich_cards", lambda ids, force=False: enriched.append(ids))

        row = run_price_audit(skip_graded=True)["items"][0]
        assert call_log == []  # no eBay comp fetch
        assert row["direction"] == "graded_unpriced"
        assert not (tmp_path / "audit.json").exists()  # full-audit cache untouched
        assert enriched == []  # no matched raw cards here — but see next test

    def test_skip_graded_scan_still_refreshes_tcg_prices(self, monkeypatch, tmp_path):
        """skip_graded must NOT skip the TCG price refresh — fresh market
        anchors are the whole point of the daily job."""
        conn = _mem_conn()
        conn.execute(
            "CREATE TABLE cards (id TEXT PRIMARY KEY, name TEXT, set_name TEXT, "
            "tcgplayer_url TEXT, tcgplayer_price_market REAL, tcgplayer_prices_json TEXT)"
        )
        conn.execute("INSERT INTO cards VALUES (?,?,?,?,?,?)", ("c9", "Pikachu", "Base", None, 10.0, None))
        conn.commit()
        item = {"item_id": "r1", "title": "Pikachu Base", "price": 5.0}
        audit_mod = _patch_audit(
            monkeypatch,
            tmp_path,
            items=[item],
            conn=conn,
            lookup=_make_lookup(None, 0),
            match=("c9", "title", "Normal"),
        )
        enriched = []
        monkeypatch.setattr(audit_mod, "enrich_cards", lambda ids, force=False: enriched.append(list(ids)))

        row = run_price_audit(skip_graded=True)["items"][0]
        assert enriched == [["c9"]]  # TCG refresh still ran
        assert row["direction"] == "underpriced"  # raw card still priced normally

    def test_remove_items_handles_none_difference(self, monkeypatch, tmp_path):
        """remove_items_from_cache must not raise abs(None) on graded_unpriced rows."""
        from app.services.price_audit import store

        monkeypatch.setattr(store, "_CACHE_FILE", JsonCacheFile(tmp_path / "audit.json"))
        (tmp_path / "audit.json").write_text(
            json.dumps(
                {
                    "items": [
                        {"item_id": "keep", "direction": "graded_unpriced", "difference": None, "is_graded": True},
                        {"item_id": "drop", "direction": "underpriced", "difference": -3.0, "is_graded": False},
                    ]
                }
            )
        )

        remove_items_from_cache({"drop"})

        cached = json.loads((tmp_path / "audit.json").read_text())
        assert [i["item_id"] for i in cached["items"]] == ["keep"]
        assert cached["total_graded"] == 1
        assert cached["total_graded_unpriced"] == 1
        assert cached["total_difference"] == 0.0

    def test_load_cached_audit_drops_now_sold_rows(self, monkeypatch, tmp_path):
        """The cached audit is shown on mount without re-scanning, so a card that
        sold/shipped after the last scan must be filtered out on read."""
        from app.services.price_audit import store

        monkeypatch.setattr(store, "_CACHE_FILE", JsonCacheFile(tmp_path / "audit.json"))
        (tmp_path / "audit.json").write_text(
            json.dumps(
                {
                    "items": [
                        {"item_id": "live", "direction": "underpriced", "difference": -2.0, "needs_update": True},
                        {"item_id": "shipped", "direction": "underpriced", "difference": -5.0, "needs_update": True},
                    ]
                }
            )
        )
        # Live eBay cache: both still "Active", but "shipped" has no stock left.
        monkeypatch.setattr(
            store,
            "load_cache",
            lambda: {
                "items": [
                    {"item_id": "live", "quantity": 1, "listing_status": "Active"},
                    {"item_id": "shipped", "quantity": 0, "listing_status": "Active"},
                ]
            },
            raising=False,
        )
        monkeypatch.setattr("app.db.inventory_db.available_counts_by_listing", dict)

        cached = store.load_cached_audit()
        assert [i["item_id"] for i in cached["items"]] == ["live"]
        assert cached["total_checked"] == 1
        assert cached["total_flagged"] == 1


# ---------------------------------------------------------------------------
# Regressions: listing classes that previously failed to match
# ---------------------------------------------------------------------------


class TestUnmatchedListingFixes:
    def test_aspects_html_entities_unescaped(self, mem_db):
        """eBay returns aspect values HTML-escaped ("Sword &amp; Shield…")."""
        _insert_card(
            mem_db,
            id="ja-SP-11",
            number="11",
            set_id="SP",
            set_name="Sword & Shield Promotional Cards",
            name_en="Basic Fire Energy",
        )
        item = {
            "title": "Fighting Energy (Mirror Holofoil) - S10b: Pokemon GO Stamp [JPN]",
            "aspects": {"Card Number": "11", "Set": "Sword &amp; Shield Promotional Cards"},
        }
        card_id, method, _finish = match_listing_to_card(item, mem_db, _set_names(mem_db), {}, {})
        assert card_id == "ja-SP-11"
        assert method == "aspects"

    def test_promo_number_without_slash(self, mem_db):
        """Black Star promo numbers (SWSH222, SM27, XY149) have no denominator."""
        _insert_card(
            mem_db,
            id="swshp-SWSH222",
            number="SWSH222",
            set_id="swshp",
            set_name="SWSH Black Star Promos",
            language="en",
            name_en="Oshawott",
        )
        item = {"title": "Oshawott SWSH222 Holo P Sword & Shield Promo Pokemon Holo Near Mint"}
        card_id, method, _finish = match_listing_to_card(item, mem_db, _set_names(mem_db), {}, {})
        assert card_id == "swshp-SWSH222"
        assert method == "promo_number"

    def test_full_fraction_number_chinese_set(self, mem_db):
        """Chinese sets store the full fraction ("1201/05") as the card number."""
        _insert_card(
            mem_db,
            id="ch-CBB1C-081",
            number="1201/05",
            set_id="CBB1C",
            set_name="Gem Pack Vol. 1",
            language="zh",
            name_en="Rockruff",
        )
        item = {"title": "Pokemon Rockruff 1201/05 Gem Pack Vol. 1 Common Holo NM TCG [CH]"}
        card_id, method, _finish = match_listing_to_card(item, mem_db, _set_names(mem_db), {}, {})
        assert card_id == "ch-CBB1C-081"
        assert method == "title"

    def test_letter_code_number_disambiguated_by_set_prefix(self, mem_db):
        """JPN energies use letter codes ("DAR/29") that recur across sets; the
        set-name prefix in the title ("25th Anniversary") must pick the right one."""
        _insert_card(
            mem_db,
            id="ja-S8a-DAR",
            number="DAR",
            set_id="S8a",
            set_name="25th Anniversary Collection",
            name_en="Darkness Energy",
        )
        _insert_card(
            mem_db,
            id="ja-S10b-DAR",
            number="DAR",
            set_id="S10b",
            set_name="Pokémon GO",
            name_en="Darkness Energy",
        )
        item = {"title": "Pokemon Darkness Energy DAR/29 25th Anniversary Normal NM TCG [JPN]"}
        card_id, method, _finish = match_listing_to_card(item, mem_db, _set_names(mem_db), {}, {})
        assert card_id == "ja-S8a-DAR"
        assert method == "letter_number"

    def test_basic_energy_name_variant(self, mem_db):
        """Listings drop the "Basic" prefix from energy names."""
        _insert_card(
            mem_db,
            id="ja-S8a-LIG",
            number="LIG",
            set_id="S8a",
            set_name="25th Anniversary Collection",
            name_en="Basic Lightning Energy",
        )
        item = {"title": "Lightning Energy 25th Anniversary Collection Pokemon Japanese Near Mint"}
        card_id, _method, _finish = match_listing_to_card(item, mem_db, _set_names(mem_db), {}, {})
        assert card_id == "ja-S8a-LIG"

    def test_japanese_set_code_alias_sm12a(self, mem_db):
        _insert_card(
            mem_db,
            id="ja-SM12a-41",
            number="41",
            set_id="SM12a",
            set_name="Tag All Stars",
            name_en="Pikachu & Zekrom-GX",
        )
        item = {"title": "Pikachu & Zekrom GX 041/173 Sm12a: Tag Team GX: Tag (Japanese) - CGC Pristine 10"}
        card_id, _method, _finish = match_listing_to_card(item, mem_db, _set_names(mem_db), {}, {})
        assert card_id == "ja-SM12a-41"


# ---------------------------------------------------------------------------
# Store-exclusive disambiguation
#
# TCGPlayer lists retail store-channel exclusives (GameStop, EB Games, …) as
# separate products that tie with the normal promo on name+number+set+finish
# but carry inflated prices.  The matcher must prefer the normal variant unless
# the listing explicitly names the store.
# ---------------------------------------------------------------------------


def _insert_url_card(
    conn, *, id, number, set_name, url, market=None, prices_json=None, variant=None, name="Teal Mask Ogerpon"
):
    conn.execute(
        "INSERT INTO cards (id, name, number, set_id, set_name, language, name_en, "
        "tcgplayer_url, tcgplayer_price_market, tcgplayer_prices_json, variant) "
        "VALUES (?, ?, ?, 'mcap', ?, 'en', ?, ?, ?, ?, ?)",
        (id, name, number, set_name, name, url, market, prices_json, variant),
    )


_MCAP = "Miscellaneous Cards & Products"


class TestStoreExclusiveUrlHelper:
    def test_flags_retail_store_slugs(self):
        for store in ("gamestop", "eb-games", "pokemon-center", "costco", "best-buy", "fossil-museum"):
            assert is_store_exclusive_url(f"x/teal-mask-ogerpon-cosmos-holo-{store}-exclusive")

    def test_apac_suffix_still_flagged(self):
        assert is_store_exclusive_url("x/flapple-022-192-eb-games-exclusive-apac")
        assert store_name_from_url("x/flapple-022-192-eb-games-exclusive-apac") == "eb-games"

    def test_blister_twin_not_flagged(self):
        assert not is_store_exclusive_url("x/pokemon-blister-exclusives-beheeyem-62-99-cosmos-holo")

    def test_none_not_flagged(self):
        assert not is_store_exclusive_url(None)


class TestAspectsPrefersNonExclusive:
    def _ogerpon_rows(self, conn):
        _insert_url_card(
            conn,
            id="mcap-p558552",
            number="024/167",
            set_name=_MCAP,
            url="x/teal-mask-ogerpon-cosmos-holo-gamestop-exclusive",
            market=54.06,
            variant="Cosmos Holo",
        )
        _insert_url_card(
            conn,
            id="mcap-p558553",
            number="024/167",
            set_name=_MCAP,
            url="x/teal-mask-ogerpon-cosmos-holo-eb-games-exclusive",
            market=80.61,
            variant="Cosmos Holo",
        )
        _insert_url_card(
            conn,
            id="mcap-p599649",
            number="024/167",
            set_name=_MCAP,
            url="x/teal-mask-ogerpon-cosmos-holo",
            market=0.22,
            variant="Cosmos Holo",
        )
        _insert_url_card(
            conn,
            id="mcap-p646871",
            number="024/167",
            set_name=_MCAP,
            url="x/teal-mask-ogerpon-twilight-masquerade-stamp",
            market=10.19,
            variant=None,
        )
        conn.commit()

    def test_prefers_normal_promo_over_gamestop_exclusive(self, mem_db):
        self._ogerpon_rows(mem_db)
        cid = _match_card_from_aspects({"Card Number": "024/167", "Set": _MCAP}, mem_db)
        assert cid == "mcap-p599649"

    def test_via_full_listing_match(self, mem_db):
        self._ogerpon_rows(mem_db)
        item = {
            "aspects": {"Card Number": "024/167", "Set": _MCAP},
            "title": "Teal Mask Ogerpon - Miscellaneous Cards & Products (NM) Cosmos Holo 024/167",
        }
        cid, method, _finish = match_listing_to_card(item, mem_db, _set_names(mem_db), {}, {})
        assert cid == "mcap-p599649"
        assert method == "aspects"

    def test_all_exclusive_group_returns_a_card(self, mem_db):
        # Both variants are exclusives (no normal sibling) — must not crash and
        # must still return a deterministic match (cheapest).
        _insert_url_card(
            mem_db,
            id="mcap-a",
            number="026/094",
            set_name=_MCAP,
            url="x/suicune-cosmos-holo-gamestop-exclusive",
            market=22.15,
            variant="Cosmos Holo",
            name="Suicune",
        )
        _insert_url_card(
            mem_db,
            id="mcap-b",
            number="026/094",
            set_name=_MCAP,
            url="x/suicune-eb-games-exclusive",
            market=66.61,
            variant="Cosmos Holo",
            name="Suicune",
        )
        mem_db.commit()
        cid = _match_card_from_aspects({"Card Number": "026/094", "Set": _MCAP}, mem_db)
        assert cid == "mcap-a"

    def test_null_url_treated_as_normal(self, mem_db):
        _insert_url_card(
            mem_db,
            id="mcap-excl",
            number="010/086",
            set_name=_MCAP,
            url="x/ho-oh-gamestop-exclusive",
            market=38.55,
            name="Ho-Oh",
        )
        _insert_url_card(
            mem_db, id="mcap-normal", number="010/086", set_name=_MCAP, url=None, market=93.82, name="Ho-Oh"
        )
        mem_db.commit()
        # Even though the NULL-url row is pricier, it is non-exclusive → preferred.
        cid = _match_card_from_aspects({"Card Number": "010/086", "Set": _MCAP}, mem_db)
        assert cid == "mcap-normal"


class TestPickCardForLanguageDemotion:
    def _rows(self, conn):
        _insert_url_card(
            conn,
            id="mcap-p558552",
            number="024/167",
            set_name=_MCAP,
            url="x/teal-mask-ogerpon-cosmos-holo-gamestop-exclusive",
            market=54.06,
            variant="Cosmos Holo",
        )
        _insert_url_card(
            conn,
            id="mcap-p599649",
            number="024/167",
            set_name=_MCAP,
            url="x/teal-mask-ogerpon-cosmos-holo",
            market=0.22,
            variant="Cosmos Holo",
        )
        conn.commit()
        return conn.execute(
            "SELECT id FROM cards WHERE number='024/167' AND set_name=? ORDER BY id", (_MCAP,)
        ).fetchall()

    def test_legacy_no_conn_keeps_first_row(self, mem_db):
        rows = self._rows(mem_db)
        # Without a conn, behaviour is unchanged: first same-language row wins.
        assert _pick_card_for_language(rows, "Teal Mask Ogerpon Cosmos Holo") == "mcap-p558552"

    def test_with_conn_demotes_exclusive(self, mem_db):
        rows = self._rows(mem_db)
        assert _pick_card_for_language(rows, "Teal Mask Ogerpon Cosmos Holo", mem_db) == "mcap-p599649"

    def test_title_naming_store_keeps_exclusive(self, mem_db):
        rows = self._rows(mem_db)
        cid = _pick_card_for_language(rows, "Teal Mask Ogerpon GameStop Exclusive Cosmos Holo", mem_db)
        assert cid == "mcap-p558552"

    def test_japanese_language_pick_unaffected(self, mem_db):
        _insert_url_card(mem_db, id="ja-x-1", number="050", set_name="Some Set", url=None, name="X")
        _insert_url_card(mem_db, id="en-x-1", number="050", set_name="Some Set", url=None, name="X")
        mem_db.commit()
        rows = mem_db.execute("SELECT id FROM cards WHERE number='050' ORDER BY id").fetchall()
        assert _pick_card_for_language(rows, "X 050 Japanese", mem_db) == "ja-x-1"
        assert _pick_card_for_language(rows, "X 050 English", mem_db) == "en-x-1"


class TestPickCardByVariantDemotion:
    def test_price_tie_prefers_non_exclusive(self, mem_db):
        cosmos = json.dumps({"Cosmos Holofoil": {"market": 0.22}})
        _insert_url_card(
            mem_db,
            id="mcap-excl",
            number="024/167",
            set_name=_MCAP,
            url="x/ogerpon-cosmos-holo-gamestop-exclusive",
            market=0.22,
            prices_json=cosmos,
            variant="Cosmos Holo",
        )
        _insert_url_card(
            mem_db,
            id="mcap-normal",
            number="024/167",
            set_name=_MCAP,
            url="x/ogerpon-cosmos-holo",
            market=0.22,
            prices_json=cosmos,
            variant="Cosmos Holo",
        )
        mem_db.commit()
        rows = mem_db.execute("SELECT id FROM cards WHERE number='024/167' ORDER BY id").fetchall()
        assert _pick_card_by_variant(rows, "Teal Mask Ogerpon Cosmos Holo", "Cosmos Holo", mem_db) == "mcap-normal"

    def test_no_finish_price_prefers_non_exclusive(self, mem_db):
        _insert_url_card(
            mem_db,
            id="mcap-excl2",
            number="099/099",
            set_name=_MCAP,
            url="x/foo-gamestop-exclusive",
            market=50.0,
            prices_json=None,
            variant="Cosmos Holo",
            name="Foo",
        )
        _insert_url_card(
            mem_db,
            id="mcap-normal2",
            number="099/099",
            set_name=_MCAP,
            url="x/foo-cosmos-holo",
            market=1.0,
            prices_json=None,
            variant="Cosmos Holo",
            name="Foo",
        )
        mem_db.commit()
        rows = mem_db.execute("SELECT id FROM cards WHERE number='099/099' ORDER BY id").fetchall()
        assert _pick_card_by_variant(rows, "Foo Cosmos Holo", "Cosmos Holo", mem_db) == "mcap-normal2"
