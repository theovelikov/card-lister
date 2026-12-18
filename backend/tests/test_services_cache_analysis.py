"""Tests for app.services.ebay_cache_analysis — fuzzy duplicate detection."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.ebay_cache_analysis import (
    _extract_language,
    _extract_pokemon_name,
    _extract_stamp,
    _extract_variant,
    _extract_year,
    _identity_key,
    _identity_set_tokens,
    _item_summary,
    _jaccard_similarity,
    _normalize_title_tokens,
    _resolve_condition,
    _resolve_finish,
    _set_key_compatible,
    extract_condition,
    extract_finish_key,
    find_duplicate_titles,
    find_fuzzy_duplicates,
    find_orphan_reassignments,
)


@pytest.fixture(autouse=True)
def verified_catalog_codes(monkeypatch):
    monkeypatch.setattr(
        "app.services.card_matching.set_resolution._set_resolution_tables",
        lambda: ((), {"ASC": "Ascended Heroes", "ASR": "Astral Radiance"}),
    )


# ---------------------------------------------------------------------------
# _normalize_title_tokens
# ---------------------------------------------------------------------------


class TestNormalizeTitleTokens:
    def test_strips_filler_words(self):
        tokens = _normalize_title_tokens("Pokemon Pikachu Holo Rare Near Mint")
        assert "pokemon" not in tokens
        assert "holo" not in tokens
        assert "near" not in tokens
        assert "mint" not in tokens
        assert "pikachu" in tokens

    def test_empty_string(self):
        assert _normalize_title_tokens("") == set()

    def test_all_filler_words(self):
        assert _normalize_title_tokens("Pokemon Card Holo Rare NM") == set()

    def test_strips_single_char_tokens(self):
        tokens = _normalize_title_tokens("A B Pikachu C")
        assert "pikachu" in tokens
        assert len([t for t in tokens if len(t) == 1]) == 0


# ---------------------------------------------------------------------------
# _jaccard_similarity
# ---------------------------------------------------------------------------


class TestJaccardSimilarity:
    def test_identical_sets(self):
        assert _jaccard_similarity({"a", "b"}, {"a", "b"}) == 1.0

    def test_disjoint_sets(self):
        assert _jaccard_similarity({"a", "b"}, {"c", "d"}) == 0.0

    def test_partial_overlap(self):
        # {a,b,c} & {b,c,d} = {b,c} -> 2/4 = 0.5
        assert _jaccard_similarity({"a", "b", "c"}, {"b", "c", "d"}) == 0.5

    def test_both_empty(self):
        assert _jaccard_similarity(set(), set()) == 1.0

    def test_one_empty(self):
        assert _jaccard_similarity({"a"}, set()) == 0.0
        assert _jaccard_similarity(set(), {"a"}) == 0.0

    def test_subset(self):
        # {a,b} & {a,b,c} = {a,b} -> 2/3
        result = _jaccard_similarity({"a", "b"}, {"a", "b", "c"})
        assert abs(result - 2 / 3) < 1e-9


# ---------------------------------------------------------------------------
# find_fuzzy_duplicates
# ---------------------------------------------------------------------------


class TestFindFuzzyDuplicates:
    def _make_item(self, item_id, title, aspects=None, **kwargs):
        item = {
            "item_id": item_id,
            "title": title,
            "sku": kwargs.get("sku", ""),
            "quantity": kwargs.get("quantity", 1),
            "price": kwargs.get("price", 3.99),
            "image_url": kwargs.get("image_url", ""),
        }
        if aspects is not None:
            item["aspects"] = aspects
        return item

    def test_aspect_match_different_titles(self):
        """Three listings for same card (same finish) with different titles → one fuzzy group."""
        cache = {
            "items": [
                self._make_item(
                    "A",
                    "Mega Gengar EX Holo 056/094 Double Rare Phantasmal Flames Pokemon (NM)",
                    aspects={"Card Name": "Mega Gengar EX", "Set": "Phantasmal Flames", "Card Number": "056/094"},
                    quantity=5,
                ),
                self._make_item(
                    "B",
                    "Pokemon Mega Gengar EX Holo Double Rare Me02: Phantasmal Flames 056/094 350 HP (NM)",
                    aspects={"Card Name": "Mega Gengar EX", "Set": "Phantasmal Flames", "Card Number": "056/094"},
                    quantity=3,
                ),
                self._make_item(
                    "C",
                    "Pokemon Mega Gengar EX Holo Me02: Phantasmal Flames 056/094 (NM)",
                    aspects={"Card Name": "Mega Gengar EX", "Set": "Phantasmal Flames", "Card Number": "056/094"},
                    quantity=1,
                ),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        assert groups[0]["match_type"] == "aspects"
        assert groups[0]["count"] == 3
        assert len(groups[0]["titles"]) == 3

    def test_same_title_excluded(self):
        """Items with identical titles should NOT appear in fuzzy results."""
        cache = {
            "items": [
                self._make_item(
                    "A", "Pikachu - Base Set", aspects={"Card Name": "Pikachu", "Set": "Base Set", "Card Number": "25"}
                ),
                self._make_item(
                    "B", "Pikachu - Base Set", aspects={"Card Name": "Pikachu", "Set": "Base Set", "Card Number": "25"}
                ),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_different_cards_not_grouped(self):
        """Different card numbers → separate cards, no group."""
        cache = {
            "items": [
                self._make_item(
                    "A", "Pikachu 25", aspects={"Card Name": "Pikachu", "Set": "Base Set", "Card Number": "25"}
                ),
                self._make_item(
                    "B", "Pikachu 58", aspects={"Card Name": "Pikachu", "Set": "Jungle", "Card Number": "58"}
                ),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_no_aspects_title_fuzzy_match(self):
        """Items without aspects but similar titles + same card number → title_fuzzy group."""
        cache = {
            "items": [
                self._make_item("A", "Charizard 4/102 Base Set Holo Rare"),
                self._make_item("B", "Charizard 4/102 Base Set Holographic"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        assert groups[0]["match_type"] == "title_fuzzy"
        assert groups[0]["count"] == 2

    def test_empty_cache(self):
        assert find_fuzzy_duplicates({"items": []}) == []
        assert find_fuzzy_duplicates({}) == []

    def test_items_include_title_field(self):
        """Each item in a fuzzy group should have a 'title' field."""
        cache = {
            "items": [
                self._make_item(
                    "A",
                    "Pikachu Base Set Card (NM)",
                    aspects={"Card Name": "Pikachu", "Set": "Base Set", "Card Number": "25"},
                ),
                self._make_item(
                    "B",
                    "Pikachu - Base Set (NM) Normal",
                    aspects={"Card Name": "Pikachu", "Set": "Base Set", "Card Number": "25"},
                ),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        for item in groups[0]["items"]:
            assert "title" in item
            assert item["title"] != ""

    def test_abbreviation_vs_full_set_name_with_card_number_grouped(self):
        """The catalog verifies ASC as Ascended Heroes without listing aspects."""
        cache = {
            "items": [
                self._make_item("A", "Ethan's Magcargo - ASC 24/217 (NM) Holo"),
                self._make_item("B", "Ethan's Magcargo 024/217 R ME: Ascended Heroes Pokemon Holo Near Mint"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        assert groups[0]["match_type"] == "title_fuzzy"

    def test_different_format_same_card_number_grouped(self):
        """ME: format vs standard format with same Pokemon + card number → grouped."""
        cache = {
            "items": [
                self._make_item("A", "Hitmontop - Ascended Heroes (NM) Holo"),
                self._make_item("B", "Hitmontop 102/217 C ME: Ascended Heroes Pokemon Holo Near Mint"),
                self._make_item("C", "Hitmontop - Ascended Heroes 102/217 (NM) Holo"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        item_ids = {it["item_id"] for it in groups[0]["items"]}
        assert item_ids == {"B", "C"}

    def test_mixed_aspects_and_no_aspects(self):
        """Items with aspects and without should be processed independently."""
        cache = {
            "items": [
                # Aspect-based group
                self._make_item(
                    "A", "Pikachu Title 1", aspects={"Card Name": "Pikachu", "Set": "Base Set", "Card Number": "25"}
                ),
                self._make_item(
                    "B", "Pikachu Title 2", aspects={"Card Name": "Pikachu", "Set": "Base Set", "Card Number": "25"}
                ),
                # No-aspects item (alone, no group)
                self._make_item("C", "Charizard 4/102 Base Set"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        assert groups[0]["match_type"] == "aspects"
        item_ids = {it["item_id"] for it in groups[0]["items"]}
        assert item_ids == {"A", "B"}


# ---------------------------------------------------------------------------
# Cross-source set-key compatibility (_set_key_compatible)
# ---------------------------------------------------------------------------


class TestSetKeyCompatible:
    def _compat(self, a, b):
        return _set_key_compatible(_identity_set_tokens(a), _identity_set_tokens(b))

    def test_db_short_vs_aspects_verbose(self):
        assert self._compat("151", "SV: Scarlet & Violet 151")

    def test_era_base_vs_subset(self):
        assert not self._compat("Scarlet & Violet", "SV: Scarlet & Violet 151")

    def test_era_base_spellings(self):
        assert self._compat("Scarlet & Violet", "SV: Scarlet & Violet")

    def test_sibling_era_sets(self):
        assert not self._compat("SV: Paldea Evolved", "SV: Obsidian Flames")

    def test_single_shared_word(self):
        assert not self._compat("Hidden Fates", "Shining Fates")

    def test_era_code_prefix(self):
        assert self._compat("SWSH10: Astral Radiance", "Astral Radiance")
        assert self._compat("Me02: Phantasmal Flames", "Phantasmal Flames")

    def test_generic_remainder_subset(self):
        """ "Scarlet & Violet Energies" strips to just {energies} — a subset of
        "Mega Evolution Energies", but they are different sets."""
        assert not self._compat("Mega Evolution Energies", "Scarlet & Violet Energies")


# ---------------------------------------------------------------------------
# Cross-source identity grouping (tier-1 bucket merging)
# ---------------------------------------------------------------------------


class TestCrossSourceGrouping:
    def _make_item(self, item_id, title, aspects=None, **kwargs):
        item = {
            "item_id": item_id,
            "title": title,
            "sku": kwargs.get("sku", ""),
            "quantity": kwargs.get("quantity", 1),
            "price": kwargs.get("price", 3.99),
            "image_url": kwargs.get("image_url", ""),
        }
        if aspects is not None:
            item["aspects"] = aspects
        return item

    def _inv(self, name, set_name, number, finish="Holo", cond="NM"):
        return {
            "card_name": name,
            "set_name": set_name,
            "card_number": number,
            "finishes": {finish},
            "conditions": {cond},
        }

    def test_db_identity_groups_with_aspects_identity(self):
        """The Nidoking case: one item keyed from DB rows (set "151"), the
        other from aspects ("SV: Scarlet & Violet 151") with an old-format
        title whose "Near Mint or Better" suffix must not read as set tokens."""
        cache = {
            "items": [
                self._make_item(
                    "A",
                    "Nidoking - 151 (NM) Holo 34/165 Darkness Stage 2 Shiburingaru #34",
                    aspects={"Card Name": "Nidoking", "Card Number": "34", "Set": "151"},
                ),
                self._make_item(
                    "B",
                    "Pokemon Nidoking 34/165 151 Rare Holo Near Mint or Better TCG",
                    aspects={"Card Name": "Nidoking", "Card Number": "034/165", "Set": "SV: Scarlet & Violet 151"},
                ),
            ]
        }
        inv = {"A": self._inv("Nidoking", "151", "34")}
        groups = find_fuzzy_duplicates(cache, inv)
        assert len(groups) == 1
        assert {it["item_id"] for it in groups[0]["items"]} == {"A", "B"}

    def test_implied_holo_rarity_groups_with_explicit_holo(self):
        """The Kangaskhan case: Double Rares only exist holofoil, so a
        "Double Rare Normal" title is the same finish as "Double Rare Holo"."""
        aspects = {"Card Name": "Kangaskhan ex", "Card Number": "115", "Set": "151"}
        cache = {
            "items": [
                self._make_item(
                    "A", "Pokemon Kangaskhan ex 115/165 151 Double Rare Holo NM TCG Colorless", aspects=aspects
                ),
                self._make_item(
                    "B", "Pokemon Kangaskhan ex 115/165 151 Double Rare Normal NM TCG Colorless", aspects=aspects
                ),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        assert groups[0]["match_type"] == "aspects"
        assert groups[0]["confidence"] == "medium"

    def test_implied_holo_does_not_absorb_reverse_holo(self):
        aspects = {"Card Name": "Kangaskhan ex", "Card Number": "115", "Set": "151"}
        cache = {
            "items": [
                self._make_item("A", "Pokemon Kangaskhan ex 115/165 151 Double Rare Normal NM TCG", aspects=aspects),
                self._make_item(
                    "B", "Pokemon Kangaskhan ex 115/165 151 Double Rare Reverse Holo NM TCG", aspects=aspects
                ),
            ]
        }
        assert find_fuzzy_duplicates(cache) == []

    def test_stamped_not_grouped_with_plain_finish(self):
        """A STAMPED variant must not merge with the plain card even when an
        implied-holo rarity would otherwise align the finishes (Reshiram case)."""
        aspects = {"Card Name": "Reshiram ex", "Card Number": "30", "Set": "Journey Together"}
        cache = {
            "items": [
                self._make_item(
                    "A", "Reshiram ex 30/159 Journey Together STAMPED Double Rare Holo NM TCG", aspects=aspects
                ),
                self._make_item(
                    "B", "Pokemon Reshiram ex 30/159 Journey Together Double Rare Normal NM TCG Fire", aspects=aspects
                ),
            ]
        }
        assert find_fuzzy_duplicates(cache) == []

    def test_stamped_groups_with_stamped(self):
        aspects = {"Card Name": "Reshiram ex", "Card Number": "30", "Set": "Journey Together"}
        cache = {
            "items": [
                self._make_item(
                    "A", "Reshiram ex 30/159 Journey Together STAMPED Double Rare Holo NM TCG", aspects=aspects
                ),
                self._make_item("B", "Reshiram ex - Journey Together (NM) STAMPED Holo 30/159 Fire", aspects=aspects),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1

    def test_chinese_not_grouped_with_english(self):
        cache = {
            "items": [
                self._make_item("A", "Koffing - 151 (NM) Reverse Holo 109/165 Darkness Basic Shibuzoh."),
                self._make_item("B", "Koffing - 151 (Simplified Chinese) (NM) Reverse Holo 109/165 [CH]"),
            ]
        }
        inv = {
            "A": self._inv("Koffing", "151", "109", finish="Reverse Holo"),
            "B": self._inv("Koffing", "151", "109", finish="Reverse Holo"),
        }
        assert find_fuzzy_duplicates(cache, inv) == []

    def test_energies_sets_not_merged(self):
        cache = {
            "items": [
                self._make_item("A", "Basic Darkness Energy - Mega Evolution Energies (NM) Reverse Holo 7"),
                self._make_item("B", "Basic Darkness Energy - Scarlet & Violet Energies (NM) Reverse Holo 7/8"),
            ]
        }
        inv = {
            "A": self._inv("Basic Darkness Energy", "Mega Evolution Energies", "7", finish="Reverse Holo"),
            "B": self._inv("Basic Darkness Energy", "Scarlet & Violet Energies", "7", finish="Reverse Holo"),
        }
        assert find_fuzzy_duplicates(cache, inv) == []


# ---------------------------------------------------------------------------
# _extract_pokemon_name
# ---------------------------------------------------------------------------


class TestExtractPokemonName:
    def test_returns_none_for_empty(self):
        assert _extract_pokemon_name("") is None

    def test_returns_none_for_all_filler(self):
        assert _extract_pokemon_name("Pokemon Card TCG NM") is None


# ---------------------------------------------------------------------------
# extract_finish_key
# ---------------------------------------------------------------------------


class TestExtractFinish:
    def test_cosmos_holo(self):
        assert extract_finish_key("Spidops - SV Black Star Promos (NM) COSMOS Holo") == "cosmos_holo"

    def test_cosmos_reverse_holo(self):
        assert (
            extract_finish_key("Bulbasaur 001/165 C 151 Pokemon Reverse Holo Near Mint COSTCO COSMOS HOLO")
            == "cosmos_reverse_holo"
        )


# ---------------------------------------------------------------------------
# Finish-type separation in fuzzy matching
# ---------------------------------------------------------------------------


class TestFinishSeparation:
    def _make_item(self, item_id, title, **kw):
        return {"item_id": item_id, "title": title, "sku": "", "quantity": 1, "price": 1.99, "image_url": "", **kw}

    def test_holo_and_reverse_holo_not_grouped(self):
        """Same card number but different finish types should NOT be grouped."""
        cache = {
            "items": [
                self._make_item("A", "Jolteon 135/165 R 151 Pokemon Holo Near Mint"),
                self._make_item("B", "Jolteon 135/165 R 151 Pokemon Reverse Holo Near Mint"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_aspect_match_different_finish_not_grouped(self):
        """Same aspects but different finishes should NOT be grouped (Tier 1)."""
        cache = {
            "items": [
                self._make_item(
                    "A",
                    "Doduo - Evolutions (NM) Normal 69/108",
                    aspects={"Card Name": "Doduo", "Set": "Evolutions", "Card Number": "69/108"},
                ),
                self._make_item(
                    "B",
                    "Doduo - Evolutions (NM) Reverse Holo 69/108",
                    aspects={"Card Name": "Doduo", "Set": "Evolutions", "Card Number": "69/108"},
                ),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_same_finish_same_number_grouped(self):
        """Same card number + same finish + different titles → grouped."""
        cache = {
            "items": [
                self._make_item("A", "Jolteon 135/165 R 151 Pokemon Holo Near Mint"),
                self._make_item("B", "Jolteon 135/165 R 151 Pokemon Near Mint HOLO"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1

    def test_energy_cards_not_grouped(self):
        """Different energy types should NOT be grouped together."""
        cache = {
            "items": [
                self._make_item("A", "Darkness Energy (Mirror Holofoil) - S10b: Pokemon GO Stamp"),
                self._make_item("B", "Fire Energy (Mirror Holofoil) - S10b: Pokemon GO Stamp"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_same_energy_type_grouped(self):
        """Same energy type, different titles → grouped."""
        cache = {
            "items": [
                self._make_item("A", "Darkness Energy (Mirror Holofoil) - S10b: Pokemon GO Stamp"),
                self._make_item("B", "Darkness Energy (Mirror Holofoil) - S10b: Pokemon GO Stamp 1"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1


# ---------------------------------------------------------------------------
# Tier 2b: name+finish matching without card numbers
# ---------------------------------------------------------------------------


class TestTier2bMatching:
    def _make_item(self, item_id, title, **kw):
        return {"item_id": item_id, "title": title, "sku": "", "quantity": 1, "price": 1.99, "image_url": "", **kw}

    def test_flareon_prismatic_reverse_holos_grouped(self):
        """Flareon PRE Reverse Holos with no X/Y card number should group."""
        cache = {
            "items": [
                self._make_item("A", "Flareon 013/131 R Prismatic Evolutions Pokemon Reverse Holo Near Mint"),
                self._make_item("B", "Flareon - Prismatic Evolutions (NM) Reverse Holo 130"),
                self._make_item("C", "Flareon - Prismatic Evolutions (NM) Reverse Holo 130 Fire"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        assert groups[0]["count"] == 3

    def test_different_sets_not_grouped(self):
        """Flareon from different sets should NOT be grouped."""
        cache = {
            "items": [
                self._make_item("A", "Flareon - Prismatic Evolutions (NM) Reverse Holo 130/131"),
                self._make_item("B", "Flareon - Vivid Voltage (NM) Reverse Holo"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_different_conditions_not_grouped(self):
        """LP and NM of the same card should NOT be grouped."""
        cache = {
            "items": [
                self._make_item("A", "Dialga - Celebrations (LP) Holo 130"),
                self._make_item("B", "Dialga - Celebrations (NM) Holo"),
                self._make_item("C", "Dialga 020/025 R Celebrations Pokemon Holo Near Mint"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        # Only the two NM items should group; LP must be separate
        assert len(groups) == 1
        item_ids = {it["item_id"] for it in groups[0]["items"]}
        assert item_ids == {"B", "C"}

    def test_different_conditions_with_aspects_not_grouped(self):
        """LP and NM with same aspects should NOT be grouped."""
        aspects = {"Card Name": "Dialga", "Set": "Celebrations", "Card Number": "020/025"}
        cache = {
            "items": [
                self._make_item("A", "Dialga - Celebrations (LP) Holo 130", aspects=aspects),
                self._make_item("B", "Dialga - Celebrations (NM) Holo", aspects=aspects),
                self._make_item("C", "Dialga 020/025 R Celebrations Pokemon Holo Near Mint", aspects=aspects),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        item_ids = {it["item_id"] for it in groups[0]["items"]}
        assert item_ids == {"B", "C"}


# ---------------------------------------------------------------------------
# find_orphan_reassignments
# ---------------------------------------------------------------------------


class TestFindOrphanReassignments:
    def test_orphan_matched_to_active(self):
        cache = {
            "items": [
                {
                    "item_id": "active1",
                    "title": "Flareon - Prismatic Evolutions (NM) Reverse Holo 130/131",
                    "sku": "",
                    "quantity": 3,
                    "price": 1.99,
                    "image_url": "",
                },
            ]
        }
        local_titles = {
            "active1": "Flareon - Prismatic Evolutions (NM) Reverse Holo 130/131",
            "ended1": "Flareon - Prismatic Evolutions (NM) Reverse Holo 130/131 Fire",
        }
        reassignments, unmatched = find_orphan_reassignments(cache, local_titles)
        assert len(reassignments) == 1
        assert reassignments[0]["old_item_id"] == "ended1"
        assert reassignments[0]["new_item_id"] == "active1"
        assert len(unmatched) == 0

    def test_no_orphans(self):
        cache = {
            "items": [
                {"item_id": "A", "title": "Pikachu", "sku": "", "quantity": 1, "price": 1, "image_url": ""},
            ]
        }
        local_titles = {"A": "Pikachu"}
        reassignments, unmatched = find_orphan_reassignments(cache, local_titles)
        assert reassignments == []
        assert unmatched == []

    def test_orphan_no_match(self):
        """Orphan with no similar active listing appears in unmatched."""
        cache = {
            "items": [
                {
                    "item_id": "active1",
                    "title": "Charizard Base Set Holo",
                    "sku": "",
                    "quantity": 1,
                    "price": 50,
                    "image_url": "",
                },
            ]
        }
        local_titles = {
            "active1": "Charizard Base Set Holo",
            "ended1": "Pikachu Jungle Reverse Holo",
        }
        reassignments, unmatched = find_orphan_reassignments(cache, local_titles)
        assert len(reassignments) == 0
        assert len(unmatched) == 1
        assert unmatched[0]["ebay_item_id"] == "ended1"
        assert unmatched[0]["title"] == "Pikachu Jungle Reverse Holo"

    def test_orphan_wrong_finish_not_matched(self):
        """Orphan with different finish type appears in unmatched."""
        cache = {
            "items": [
                {
                    "item_id": "active1",
                    "title": "Flareon - Prismatic Evolutions (NM) Holo",
                    "sku": "",
                    "quantity": 1,
                    "price": 1.99,
                    "image_url": "",
                },
            ]
        }
        local_titles = {
            "active1": "Flareon - Prismatic Evolutions (NM) Holo",
            "ended1": "Flareon - Prismatic Evolutions (NM) Reverse Holo 130/131",
        }
        reassignments, unmatched = find_orphan_reassignments(cache, local_titles)
        assert len(reassignments) == 0
        assert len(unmatched) == 1
        assert unmatched[0]["ebay_item_id"] == "ended1"

    def test_empty_cache(self):
        reassignments, unmatched = find_orphan_reassignments({"items": []}, {"A": "Title"})
        assert reassignments == []
        assert len(unmatched) == 1
        assert unmatched[0]["ebay_item_id"] == "A"

        reassignments2, unmatched2 = find_orphan_reassignments({}, {"A": "Title"})
        assert reassignments2 == []
        assert len(unmatched2) == 1

    def test_mixed_matched_and_unmatched(self):
        """Some orphans match active listings, others don't."""
        cache = {
            "items": [
                {
                    "item_id": "active1",
                    "title": "Flareon - Prismatic Evolutions (NM) Reverse Holo 130/131",
                    "sku": "",
                    "quantity": 3,
                    "price": 1.99,
                    "image_url": "",
                },
            ]
        }
        local_titles = {
            "active1": "Flareon - Prismatic Evolutions (NM) Reverse Holo 130/131",
            "ended1": "Flareon - Prismatic Evolutions (NM) Reverse Holo 130/131 Fire",
            "ended2": "Gengar Trick or Trade Holo 66",
        }
        reassignments, unmatched = find_orphan_reassignments(cache, local_titles)
        assert len(reassignments) == 1
        assert reassignments[0]["old_item_id"] == "ended1"
        assert len(unmatched) == 1
        assert unmatched[0]["ebay_item_id"] == "ended2"

    def test_orphan_empty_title_in_unmatched(self):
        """Orphan with empty title still appears in unmatched."""
        cache = {
            "items": [
                {"item_id": "active1", "title": "Pikachu", "sku": "", "quantity": 1, "price": 1, "image_url": ""},
            ]
        }
        local_titles = {
            "active1": "Pikachu",
            "ended1": "",
        }
        reassignments, unmatched = find_orphan_reassignments(cache, local_titles)
        assert len(reassignments) == 0
        assert len(unmatched) == 1
        assert unmatched[0]["ebay_item_id"] == "ended1"
        assert unmatched[0]["title"] == ""

    def test_sku_match_reassigns_across_refresh(self):
        """A refreshed listing keeps its SKU under a new item_id -> SKU match wins.

        Mirrors the Roggenrola case: orphan title lacks structured data but its
        storage_location equals the active listing's sku.
        """
        cache = {
            "items": [
                {
                    "item_id": "new1",
                    "title": "Pokemon Roggenrola 043/174 White Flare Common Holo NM TCG",
                    "sku": "jap9",
                    "quantity": 1,
                    "price": 2.29,
                    "image_url": "",
                    "aspects": {"Card Name": "Roggenrola", "Set": "White Flare", "Card Number": "043"},
                },
            ]
        }
        local_titles = {"ended1": "Roggenrola 043/086 C White Flare Pokemon Japanese Holo NM Master Ball"}
        meta = {"ended1": {"storage_locations": ["jap9"], "db_row_ids": [7]}}
        reassignments, unmatched = find_orphan_reassignments(cache, local_titles, meta)
        assert len(reassignments) == 1
        assert reassignments[0]["new_item_id"] == "new1"
        assert reassignments[0]["match_type"] == "sku"
        assert unmatched == []

    def test_sku_match_requires_same_pokemon(self):
        """A reused storage slot must not reassign to a different card."""
        cache = {
            "items": [
                {
                    "item_id": "new1",
                    "title": "Pokemon Pikachu 58/102 Base Set Holo NM",
                    "sku": "slotA",
                    "quantity": 1,
                    "price": 1,
                    "image_url": "",
                    "aspects": {"Card Name": "Pikachu"},
                },
            ]
        }
        local_titles = {"ended1": "Charizard - Base Set (NM) Holo 4/102"}
        meta = {"ended1": {"storage_locations": ["slotA"], "db_row_ids": [1]}}
        reassignments, unmatched = find_orphan_reassignments(cache, local_titles, meta)
        assert reassignments == []
        assert unmatched[0]["ebay_item_id"] == "ended1"
        assert unmatched[0]["db_row_ids"] == [1]

    def test_different_set_not_merged(self):
        """Same Pokemon + finish but different set/number must not merge (reprint guard)."""
        cache = {
            "items": [
                {
                    "item_id": "active1",
                    "title": "Mr. Mime - 151 (NM) Reverse Holo 122/165",
                    "sku": "Box9",
                    "quantity": 1,
                    "price": 1,
                    "image_url": "",
                    "aspects": {"Card Name": "Mr. Mime", "Set": "151", "Card Number": "122"},
                },
            ]
        }
        # Orphan is the BREAKthrough printing (#97), a different card.
        local_titles = {"ended1": "Mr. Mime - BREAKthrough (NM) Reverse Holo"}
        meta = {"ended1": {"storage_locations": ["Box1"], "card_number": "97", "set_name": "BREAKthrough"}}
        reassignments, unmatched = find_orphan_reassignments(cache, local_titles, meta)
        assert reassignments == []
        assert unmatched[0]["ebay_item_id"] == "ended1"

    def test_no_active_match_wrong_finish(self):
        """Reverse-Holo orphan with only a Normal active stays unmatched (needs recreate)."""
        cache = {
            "items": [
                {
                    "item_id": "active1",
                    "title": "Pokemon Weedle 1/185 Vivid Voltage Common Normal LP TCG",
                    "sku": "Box2",
                    "quantity": 1,
                    "price": 1,
                    "image_url": "",
                    "aspects": {"Card Name": "Weedle", "Set": "Vivid Voltage", "Card Number": "1"},
                },
            ]
        }
        local_titles = {"ended1": "Weedle - Vivid Voltage (NM) Reverse Holo"}
        meta = {"ended1": {"storage_locations": ["Box1 - 16-22"]}}
        reassignments, unmatched = find_orphan_reassignments(cache, local_titles, meta)
        assert reassignments == []
        assert unmatched[0]["ebay_item_id"] == "ended1"


# ---------------------------------------------------------------------------
# find_duplicate_titles (existing — regression tests)
# ---------------------------------------------------------------------------


class TestFindDuplicateTitles:
    def test_no_duplicates(self):
        cache = {
            "items": [
                {"title": "Title A", "item_id": "1"},
                {"title": "Title B", "item_id": "2"},
            ]
        }
        groups = find_duplicate_titles(cache)
        assert len(groups) == 0

    def _make(self, item_id, title):
        return {"title": title, "item_id": item_id, "sku": "", "quantity": 1, "price": 1.0, "image_url": ""}

    def test_case_and_whitespace_normalized(self):
        cache = {
            "items": [
                self._make("1", "Pikachu 025/100  Reverse Holo (NM)"),
                self._make("2", "pikachu 025/100 reverse holo (nm)"),
            ]
        }
        groups = find_duplicate_titles(cache)
        assert len(groups) == 1
        assert groups[0]["count"] == 2

    def test_relist_counter_suffix_normalized(self):
        cache = {
            "items": [
                self._make("1", "Pikachu 025/100 Reverse Holo (NM)"),
                self._make("2", "Pikachu 025/100 Reverse Holo (NM) (2)"),
            ]
        }
        groups = find_duplicate_titles(cache)
        assert len(groups) == 1

    def test_jpn_bracket_still_splits(self):
        cache = {
            "items": [
                self._make("1", "Pikachu 025/100 Reverse Holo (NM)"),
                self._make("2", "Pikachu 025/100 Reverse Holo (NM) [JPN]"),
            ]
        }
        groups = find_duplicate_titles(cache)
        assert len(groups) == 0


# ---------------------------------------------------------------------------
# Inventory-DB identity resolution in find_fuzzy_duplicates
# ---------------------------------------------------------------------------


class TestInventoryIdentityResolution:
    def _make_item(self, item_id, title, aspects=None, price=1.99):
        item = {"item_id": item_id, "title": title, "sku": "", "quantity": 1, "price": price, "image_url": ""}
        if aspects is not None:
            item["aspects"] = aspects
        return item

    _PIKA_ASPECTS = {
        "Card Name": "Pikachu",
        "Set": "Prismatic Evolutions",
        "Card Number": "056/094",
        "Language": "English",
    }

    def _inv(self, finishes=(), conditions=(), card_name="", set_name="", card_number=""):
        return {
            "language": "en",
            "card_name": card_name,
            "set_name": set_name,
            "card_number": card_number,
            "conditions": set(conditions),
            "finishes": set(finishes),
        }

    def _inv_pika(self, **kw):
        """Inventory entry with the full Pikachu identity — DB attributes are
        only trusted when the rows carry a trusted identity."""
        kw.setdefault("card_name", "Pikachu")
        kw.setdefault("set_name", "Prismatic Evolutions")
        kw.setdefault("card_number", "056/094")
        return self._inv(**kw)

    def test_db_finish_resolves_finishless_title_high_confidence(self):
        """One title omits the finish word; DB says both are Reverse Holo → grouped, high."""
        cache = {
            "items": [
                self._make_item("A", "Pikachu - Prismatic Evolutions 056/094 (NM) Reverse Holo", self._PIKA_ASPECTS),
                self._make_item("B", "Pikachu 056/094 Prismatic Evolutions Pokemon TCG (NM)", self._PIKA_ASPECTS),
            ]
        }
        inv = {
            "A": self._inv_pika(finishes={"Reverse Holo"}),
            "B": self._inv_pika(finishes={"Reverse Holo"}),
        }
        groups = find_fuzzy_duplicates(cache, inv)
        assert len(groups) == 1
        assert groups[0]["confidence"] == "high"
        assert groups[0]["match_type"] == "internal"

    def test_db_attributes_ignored_without_db_identity(self):
        """DB finish rows with blank identity (reassigned/backfilled rows) must
        not vouch for a finishless title (Larry's Staraptor 'Rare TCG' bug)."""
        cache = {
            "items": [
                self._make_item("A", "Pikachu - Prismatic Evolutions 056/094 (NM) Reverse Holo", self._PIKA_ASPECTS),
                self._make_item("B", "Pikachu 056/094 Prismatic Evolutions Pokemon TCG (NM)", self._PIKA_ASPECTS),
            ]
        }
        inv = {
            "A": self._inv(finishes={"Reverse Holo"}),
            "B": self._inv(finishes={"Reverse Holo"}),
        }
        groups = find_fuzzy_duplicates(cache, inv)
        assert len(groups) == 0

    def test_without_db_finishless_title_stays_split(self):
        """Same pair without inventory data: missing finish defaults to normal → not grouped."""
        cache = {
            "items": [
                self._make_item("A", "Pikachu - Prismatic Evolutions 056/094 (NM) Reverse Holo", self._PIKA_ASPECTS),
                self._make_item("B", "Pikachu 056/094 Prismatic Evolutions Pokemon TCG (NM)", self._PIKA_ASPECTS),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_full_db_identity_is_internal_match(self):
        cache = {
            "items": [
                self._make_item("A", "Pikachu - Prismatic Evolutions 056/094 (NM) Holo"),
                self._make_item("B", "Pikachu 056/094 Prismatic Evolutions Pokemon Holo Near Mint"),
            ]
        }
        inv = {
            "A": self._inv(
                finishes={"Holo"}, card_name="Pikachu", set_name="Prismatic Evolutions", card_number="056/094"
            ),
            "B": self._inv(finishes={"Holo"}, card_name="Pikachu", set_name="Prismatic Evolutions", card_number="056"),
        }
        groups = find_fuzzy_duplicates(cache, inv)
        assert len(groups) == 1
        assert groups[0]["match_type"] == "internal"
        assert groups[0]["confidence"] == "high"

    def test_explicit_title_finishes_disagreeing_never_grouped(self):
        """Titles explicitly naming different finishes are different cards —
        even when the DB claims both are the same finish (Noctowl bug), the
        explicit title wins the grouping key."""
        cache = {
            "items": [
                self._make_item("A", "Pikachu - Prismatic Evolutions 056/094 (NM) Reverse Holo", self._PIKA_ASPECTS),
                self._make_item("B", "Pikachu 056/094 Prismatic Evolutions (NM) Poke Ball Holo", self._PIKA_ASPECTS),
            ]
        }
        inv = {
            "A": self._inv_pika(finishes={"Poke Ball Holo"}),
            "B": self._inv_pika(finishes={"Poke Ball Holo"}),
        }
        groups = find_fuzzy_duplicates(cache, inv)
        assert len(groups) == 0

    def test_db_vs_title_finish_contradiction_flags_medium(self):
        """A member whose DB finish disagrees with its explicit title finish
        still groups by title, but the group is downgraded to medium."""
        cache = {
            "items": [
                self._make_item("A", "Pikachu - Prismatic Evolutions 056/094 (NM) Reverse Holo", self._PIKA_ASPECTS),
                self._make_item(
                    "B", "Pikachu 056/094 Prismatic Evolutions Pokemon TCG (NM) Reverse Holo", self._PIKA_ASPECTS
                ),
            ]
        }
        inv = {"A": self._inv_pika(finishes={"Poke Ball Holo"})}
        groups = find_fuzzy_duplicates(cache, inv)
        assert len(groups) == 1
        assert groups[0]["confidence"] == "medium"

    def test_contaminated_aspects_not_grouped_with_real_listing(self):
        """A Trick-or-Trade listing carrying donor Lost Origin aspects must not merge
        with the real Lost Origin listing (fix_contaminated_aspects hazard)."""
        lost_origin = {"Card Name": "Trevenant", "Set": "Lost Origin", "Card Number": "017/196"}
        cache = {
            "items": [
                self._make_item("A", "Trevenant 017/196 Lost Origin Pokemon Holo (NM)", lost_origin),
                self._make_item("B", "Pokemon Trevenant Trick or Trade BOOster Holo (NM)", lost_origin),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_missing_card_number_aspect_crosses_pools_via_db(self):
        """Item lacking the Card Number aspect but with full DB identity groups
        with its aspect-bearing twin."""
        cache = {
            "items": [
                self._make_item("A", "Pikachu - Prismatic Evolutions 056/094 (NM) Holo", self._PIKA_ASPECTS),
                self._make_item(
                    "B",
                    "Pikachu 056/094 Prismatic Evolutions Pokemon Holo Near Mint",
                    {"Card Name": "Pikachu", "Set": "Prismatic Evolutions"},
                ),
            ]
        }
        inv = {
            "B": self._inv(
                finishes={"Holo"}, card_name="Pikachu", set_name="Prismatic Evolutions", card_number="056/094"
            ),
        }
        groups = find_fuzzy_duplicates(cache, inv)
        assert len(groups) == 1
        ids = {it["item_id"] for it in groups[0]["items"]}
        assert ids == {"A", "B"}

    def test_missing_condition_defaults_to_nm_medium(self):
        """No condition anywhere on one title → treated as NM but flagged medium."""
        cache = {
            "items": [
                self._make_item("A", "Pikachu - Prismatic Evolutions 056/094 (NM) Holo", self._PIKA_ASPECTS),
                self._make_item("B", "Pikachu 056/094 Prismatic Evolutions Pokemon Holo", self._PIKA_ASPECTS),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        assert groups[0]["confidence"] == "medium"

    def test_high_confidence_group_skips_price_gate(self):
        cache = {
            "items": [
                self._make_item("A", "Pikachu - Prismatic Evolutions 056/094 (NM) Holo", self._PIKA_ASPECTS, price=2.0),
                self._make_item(
                    "B", "Pikachu 056/094 Prismatic Evolutions Pokemon Holo Near Mint", self._PIKA_ASPECTS, price=10.0
                ),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        assert groups[0]["confidence"] == "high"

    def test_medium_confidence_group_price_gated(self):
        """Medium groups (defaulted condition) with a >1.4x price spread stay split."""
        cache = {
            "items": [
                self._make_item("A", "Pikachu - Prismatic Evolutions 056/094 Holo", self._PIKA_ASPECTS, price=2.0),
                self._make_item(
                    "B", "Pikachu 056/094 Prismatic Evolutions Pokemon TCG Holo", self._PIKA_ASPECTS, price=10.0
                ),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_bare_ball_stamp_not_grouped_with_plain(self):
        """A bare "Pokeball" (no holo/reverse word) is a stamped variant, not
        normal — must not merge with the plain listing (Larry's Staraptor bug)."""
        aspects = {"Card Name": "Larry's Staraptor", "Set": "Ascended Heroes", "Card Number": "170/217"}
        cache = {
            "items": [
                self._make_item(
                    "A", "Pokemon Larry's Staraptor 170/217 Ascended Heroes Rare Pokeball Colorless", aspects
                ),
                self._make_item("B", "Pokemon Larry's Staraptor 170/217 Ascended Heroes Rare TCG", aspects),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_db_finish_junk_suffix_variants_still_resolve(self):
        """DB finish rows differing only by title-fragment junk ("... 150",
        "... 150 Colorless") must still resolve as one DB finish."""
        aspects = {"Card Name": "Larry's Staraptor", "Set": "Ascended Heroes", "Card Number": "170/217"}
        cache = {
            "items": [
                self._make_item(
                    "A", "Larry's Staraptor - Ascended Heroes (NM) Energy Symbol Reverse Holo Colorless", aspects
                ),
                self._make_item("B", "Pokemon Larry's Staraptor 170/217 Ascended Heroes Rare NM TCG", aspects),
            ]
        }
        inv = {
            "A": self._inv(
                finishes={"Energy Symbol Reverse Holo"},
                card_name="Larry's Staraptor",
                set_name="Ascended Heroes",
                card_number="170/217",
            ),
            "B": self._inv(
                finishes={"Energy Symbol Reverse Holo 150", "Energy Symbol Reverse Holo"},
                card_name="Larry's Staraptor",
                set_name="Ascended Heroes",
                card_number="170/217",
            ),
        }
        groups = find_fuzzy_duplicates(cache, inv)
        assert len(groups) == 1
        assert groups[0]["confidence"] == "high"

    def test_ball_stamp_spelling_variants_grouped(self):
        """ "Pokeball" and "Poke Ball" spellings of the same stamp now compare equal."""
        cache = {
            "items": [
                self._make_item("A", "Pikachu - Prismatic Evolutions 056/094 (NM) Poke Ball Holo", self._PIKA_ASPECTS),
                self._make_item("B", "Pikachu 056/094 Prismatic Evolutions (NM) Pokeball Holo", self._PIKA_ASPECTS),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1


# ---------------------------------------------------------------------------
# _extract_stamp
# ---------------------------------------------------------------------------


class TestExtractStamp:
    def test_energy_symbol(self):
        assert (
            _extract_stamp("Galarian Zigzagoon - Ascended Heroes (NM) Energy Symbol Reverse Holo 70") == "energy symbol"
        )

    def test_dusk_ball(self):
        assert _extract_stamp("Galarian Zigzagoon - Ascended Heroes (NM) Dusk Ball Reverse Holo") == "dusk ball"

    def test_team_rocket(self):
        assert (
            _extract_stamp("Team Rocket's Exeggcute - Ascended Heroes (NM) Team Rocket Reverse Holo") == "team rocket"
        )

    def test_darkness_energy_old_format(self):
        assert (
            _extract_stamp("Galarian Zigzagoon 130/217 C ME: Ascended Heroes NM DARKNESS ENERGY Reverse Holo")
            == "darkness energy"
        )

    def test_pokeball_variant(self):
        assert (
            _extract_stamp("Hop's Cramorant 177/217 UC ME: Ascended Heroes Pokemon NM POKEBALL Reverse Holo")
            == "pokeball"
        )

    def test_no_stamp(self):
        assert _extract_stamp("Flareon - Prismatic Evolutions (NM) Reverse Holo 130/131") == ""

    def test_pokeball_variant_non_reverse(self):
        assert _extract_stamp("Sylveon 040/131 R Prismatic Evolutions Pokemon Holo Near Mint (POKEBALL)") == "pokeball"

    def test_master_ball_variant_non_reverse(self):
        assert (
            _extract_stamp("Sylveon 040/131 R Prismatic Evolutions Pokemon Holo Near Mint (MASTER BALL)")
            == "master ball"
        )

    def test_masterball_one_word(self):
        assert (
            _extract_stamp("Cottonee 007/131 C Prismatic Evolutions Pokemon Reverse Holo NM MASTERBALL") == "masterball"
        )

    def test_non_reverse_holo_returns_empty(self):
        assert _extract_stamp("Pikachu - Base Set (NM) Holo") == ""

    def test_normal_card_returns_empty(self):
        assert _extract_stamp("Pikachu - Base Set (NM) Near Mint") == ""


# ---------------------------------------------------------------------------
# extract_condition
# ---------------------------------------------------------------------------


class TestExtractCondition:
    def test_nm_parenthetical(self):
        assert extract_condition("Dialga - Celebrations (NM) Holo") == "nm"

    def test_lp_parenthetical(self):
        assert extract_condition("Dialga - Celebrations (LP) Holo 130") == "lp"

    def test_near_mint_spelled_out(self):
        assert extract_condition("Dialga 020/025 R Celebrations Pokemon Holo Near Mint") == "nm"

    def test_mp(self):
        assert extract_condition("Pikachu - Base Set (MP) Holo") == "mp"

    def test_hp(self):
        assert extract_condition("Pikachu - Base Set (HP) Holo") == "hp"

    def test_dmg(self):
        assert extract_condition("Pikachu - Base Set (DMG) Holo") == "dmg"

    def test_no_condition(self):
        assert extract_condition("Pikachu - Base Set Holo") == ""

    def test_lightly_played_spelled_out(self):
        assert extract_condition("Pikachu 025/165 Lightly Played Holo") == "lp"


# ---------------------------------------------------------------------------
# Stamp separation in fuzzy matching
# ---------------------------------------------------------------------------


class TestStampSeparation:
    def _make_item(self, item_id, title, **kw):
        return {"item_id": item_id, "title": title, "sku": "", "quantity": 1, "price": 1.99, "image_url": "", **kw}

    def test_different_stamps_not_grouped(self):
        """Same Pokemon, same set, different stamps → NOT grouped."""
        cache = {
            "items": [
                self._make_item("A", "Galarian Zigzagoon - Ascended Heroes (NM) Energy Symbol Reverse Holo 70"),
                self._make_item("B", "Galarian Zigzagoon - Ascended Heroes (NM) Dusk Ball Reverse Holo"),
                self._make_item("C", "Galarian Zigzagoon - Ascended Heroes (NM) Energy Symbol Reverse Holo 70 70 HP"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        # A and C should group (same stamp), B should NOT be in that group
        for g in groups:
            item_ids = {it["item_id"] for it in g["items"]}
            assert "B" not in item_ids or item_ids == {"B"}

    def test_same_stamp_still_grouped(self):
        """Same stamp, minor title variations → still grouped."""
        cache = {
            "items": [
                self._make_item("A", "Galarian Zigzagoon - Ascended Heroes (NM) Energy Symbol Reverse Holo 70"),
                self._make_item("B", "Galarian Zigzagoon - Ascended Heroes (NM) Energy Symbol Reverse Holo 70 70 HP"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        assert groups[0]["count"] == 2

    def test_stamps_separated_with_card_number(self):
        """Tier 2a: same card number but different stamps → NOT grouped."""
        cache = {
            "items": [
                self._make_item("A", "Hitmontop 102/217 C ME: Ascended Heroes Pokemon NM DUSK BALL Reverse Holo"),
                self._make_item("B", "Hitmontop 102/217 C ME: Ascended Heroes Pokemon NM FIGHTING ENERGY Reverse Holo"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_masterball_one_word_not_grouped_with_regular(self):
        """MASTERBALL (one word) reverse holo vs regular reverse holo → NOT grouped."""
        cache = {
            "items": [
                self._make_item("A", "Cottonee - SV: Prismatic Evolutions (NM) Reverse Holofoil", price=1.99),
                self._make_item(
                    "B", "Cottonee 007/131 C Prismatic Evolutions Pokemon Reverse Holo NM MASTERBALL", price=4.99
                ),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_exeggcute_stamps_separated(self):
        """Energy Symbol vs Team Rocket stamps → NOT grouped together."""
        cache = {
            "items": [
                self._make_item("A", "Team Rocket's Exeggcute - Ascended Heroes (NM) Energy Symbol Reverse Holo"),
                self._make_item("B", "Team Rocket's Exeggcute - Ascended Heroes (NM) Energy Symbol Reverse Holo 60"),
                self._make_item("C", "Team Rocket's Exeggcute - Ascended Heroes (NM) Team Rocket Reverse Holo"),
                self._make_item("D", "Team Rocket's Exeggcute - Ascended Heroes (NM) Team Rocket Reverse Holo 60"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        for g in groups:
            item_ids = {it["item_id"] for it in g["items"]}
            # Each group should only contain same-stamp items
            assert item_ids <= {"A", "B"} or item_ids <= {"C", "D"}


# ---------------------------------------------------------------------------
# _extract_variant
# ---------------------------------------------------------------------------


class TestExtractVariant:
    def test_v(self):
        assert _extract_variant("Hisuian Samurott V - ASR 101/189 (NM) Holo") == "v"

    def test_vstar(self):
        assert _extract_variant("Hisuian Samurott VSTAR - (NM) Holo [JPN]") == "vstar"

    def test_vmax(self):
        assert _extract_variant("Pikachu VMAX - Vivid Voltage (NM) Holo") == "vmax"

    def test_ex(self):
        assert _extract_variant("Mega Gengar ex 056/094 Double Rare") == "ex"

    def test_gx(self):
        assert _extract_variant("Charizard GX - Burning Shadows (NM) Holo") == "gx"

    def test_no_variant(self):
        assert _extract_variant("Pikachu - Base Set (NM) Holo") == ""

    def test_no_variant_reverse_holo(self):
        assert _extract_variant("Flareon - Prismatic Evolutions (NM) Reverse Holo") == ""


# ---------------------------------------------------------------------------
# _extract_language
# ---------------------------------------------------------------------------


class TestExtractLanguage:
    def test_case_insensitive(self):
        assert _extract_language("Card [jpn]") == "jpn"


# ---------------------------------------------------------------------------
# Variant and language separation in fuzzy matching
# ---------------------------------------------------------------------------


class TestVariantLanguageSeparation:
    def _make_item(self, item_id, title, **kw):
        return {"item_id": item_id, "title": title, "sku": "", "quantity": 1, "price": 1.99, "image_url": "", **kw}

    def test_v_vs_vstar_not_grouped(self):
        """V and VSTAR are different cards → NOT grouped."""
        cache = {
            "items": [
                self._make_item("A", "Hisuian Samurott V - (NM) Holo [JPN]"),
                self._make_item("B", "Hisuian Samurott VSTAR - (NM) Holo [JPN]"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_jpn_vs_english_not_grouped(self):
        """JPN and English versions → NOT grouped."""
        cache = {
            "items": [
                self._make_item("A", "Hisuian Samurott V - (NM) Holo [JPN]"),
                self._make_item("B", "Hisuian Samurott V - ASR 101/189 (NM) Holo"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_different_card_numbers_not_grouped(self):
        """Same variant but different card numbers (regular vs alt art) → NOT grouped."""
        cache = {
            "items": [
                self._make_item("A", "Hisuian Samurott V - ASR 101/189 (NM) Holo"),
                self._make_item("B", "Hisuian Samurott V - ASR 176/189 (NM) Holo"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_same_variant_same_language_still_grouped(self):
        """Same card, same variant, minor title differences → still grouped."""
        cache = {
            "items": [
                self._make_item("A", "Hisuian Samurott V - ASR 101/189 (NM) Holo"),
                self._make_item("B", "Hisuian Samurott V - Astral Radiance 101/189 (NM) Holo"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1


# ---------------------------------------------------------------------------
# Set separation and COSMOS finish
# ---------------------------------------------------------------------------


class TestSetAndCosmosSeparation:
    def _make_item(self, item_id, title, **kw):
        return {"item_id": item_id, "title": title, "sku": "", "quantity": 1, "price": 1.99, "image_url": "", **kw}

    def test_same_set_still_grouped(self):
        """Same Pokemon, same set, minor differences → still grouped."""
        cache = {
            "items": [
                self._make_item("A", "Swablu - BREAKthrough (LP) Normal 40"),
                self._make_item("B", "Swablu - BREAKthrough (LP) Normal 40 40 HP"),
                self._make_item("C", "Swablu - BREAKthrough (LP) Normal 40 Colorless"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        assert groups[0]["count"] == 3

    def test_cosmos_holo_not_grouped_with_regular(self):
        """Cosmos Holo and regular Holo → NOT grouped."""
        cache = {
            "items": [
                self._make_item("A", "Spidops - SV Black Star Promos (NM) Holo"),
                self._make_item("B", "Spidops - SV Black Star Promos (NM) COSMOS Holo"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_cosmos_reverse_not_grouped_with_regular_reverse(self):
        """Cosmos reverse holo and regular reverse holo → NOT grouped."""
        cache = {
            "items": [
                self._make_item("A", "Bulbasaur 001/165 C 151 Pokemon Reverse Holo Near Mint"),
                self._make_item("B", "Bulbasaur 001/165 C 151 Pokemon Reverse Holo Near Mint COSTCO COSMOS HOLO"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_three_different_sets_all_separated(self):
        """Three different sets → no groups."""
        cache = {
            "items": [
                self._make_item("A", "Ponyta - Flashfire (LP) Normal 60"),
                self._make_item("B", "Ponyta - Generations (LP) Normal 60"),
                self._make_item("C", "Ponyta - Steam Siege (LP) Normal 60"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0


class TestExtractYear:
    def test_2024(self):
        assert _extract_year("Pikachu - 018/091 - Trick or Trade BOOster 2024 (NM) Holo") == "2024"

    def test_no_year(self):
        assert _extract_year("Pikachu - Base Set (NM) Holo") == ""

    def test_2025(self):
        assert _extract_year("Cryogonal Holiday Promo 2025 NEAR MINT Stamp") == "2025"


class TestYearSeparation:
    def _make_item(self, item_id, title, **kw):
        return {"item_id": item_id, "title": title, "sku": "", "quantity": 1, "price": 1.99, "image_url": "", **kw}

    def test_different_years_not_grouped(self):
        """Trick or Trade 2023 vs 2024 → NOT grouped."""
        cache = {
            "items": [
                self._make_item("A", "Pikachu - Trick or Trade BOOster 2023 (NM) Holo"),
                self._make_item("B", "Pikachu - 018/091 - Trick or Trade BOOster 2024 (NM) Holo"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_same_year_still_grouped(self):
        """Same year Trick or Trade → still grouped."""
        cache = {
            "items": [
                self._make_item("A", "Dusknoir 062/172 Holo Pokemon Trick or Trade 2023 NM"),
                self._make_item("B", "Dusknoir - Trick or Trade BOOster 2023 (NM) Holo"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1


class TestSetTokenPokemonExclusion:
    def test_multiword_pokemon_name_excluded_from_set_tokens(self):
        """Multi-word Pokemon names should have each word excluded from set tokens."""
        from app.services.ebay_cache_analysis import _extract_set_tokens

        tokens = _extract_set_tokens("Ethan's Magcargo - Ascended Heroes (NM) Holo")
        assert "ethans" not in tokens
        assert "magcargo" not in tokens
        assert "ascended" in tokens
        assert "heroes" in tokens

    def test_single_word_pokemon_excluded(self):
        from app.services.ebay_cache_analysis import _extract_set_tokens

        tokens = _extract_set_tokens("Flareon - Prismatic Evolutions (NM) Reverse Holo 130/131")
        assert "flareon" not in tokens
        assert "prismatic" in tokens
        assert "evolutions" in tokens


class TestPromoNumberSplit:
    def _make_item(self, item_id, title, **kw):
        return {"item_id": item_id, "title": title, "sku": "", "quantity": 1, "price": 1.99, "image_url": "", **kw}

    def test_promo_vs_numbered_not_grouped(self):
        """Card with set number vs Promo-only card → NOT grouped."""
        cache = {
            "items": [
                self._make_item("A", "Mega Lucario ex - Mega Evolution 77/132 Double Rare (NM) Holo"),
                self._make_item("B", "Mega Lucario ex - Mega Evolution Promo (NM) Holo"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 0

    def test_promo_with_number_still_grouped(self):
        """Both have card number, one also says Promo → still grouped."""
        cache = {
            "items": [
                self._make_item("A", "Electabuzz - Miscellaneous Cards & Products (NM) Cosmos Holo"),
                self._make_item("B", "Electabuzz - Miscellaneous Cards & Products 125/165 Promo (NM) Cosmos Holo"),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1


# ---------------------------------------------------------------------------
# _item_summary condition
# ---------------------------------------------------------------------------


class TestItemSummaryCondition:
    def test_graded_slab(self):
        summary = _item_summary({"item_id": "1", "condition_id": 2750})
        assert summary["condition"] == "Graded"

    def test_raw_condition_from_sku(self):
        summary = _item_summary({"item_id": "1", "sku": "PKMN-charizard-LP-holo"})
        assert summary["condition"] == "LP"

    def test_raw_condition_from_title(self):
        summary = _item_summary({"item_id": "1", "title": "Pikachu (MP) Base Set"})
        assert summary["condition"] == "MP"

    def test_defaults_to_nm(self):
        summary = _item_summary({"item_id": "1", "title": "Pikachu Base Set"})
        assert summary["condition"] == "NM"


# ---------------------------------------------------------------------------
# Aspect/eBay-descriptor resolution sources
# ---------------------------------------------------------------------------


class TestAspectFinishSource:
    """The Finish item specific fills a finish the title never states.

    Without it, a TCGplayer-export title ("… Prismatic Evolutions Common TCG")
    resolves to "normal" and never meets its correctly-titled Poke Ball Holo
    twin — the blind spot that hid every real duplicate in production.
    """

    def _item(self, item_id, title, finish, **kw):
        # resolved_condition is the enrichment-populated eBay descriptor; every
        # cached item carries one, so omitting it here would make these groups
        # look condition-defaulted in a way production never is.
        return {
            "item_id": item_id,
            "title": title,
            "sku": "",
            "quantity": 1,
            "price": 1.99,
            "image_url": "",
            "resolved_condition": "NM",
            "aspects": {
                "Language": "English",
                "Card Name": "Black Belt's Training",
                "Set": "Prismatic Evolutions",
                "Card Number": "99",
                "Finish": finish,
            },
            **kw,
        }

    def test_aspect_finish_fills_a_titleless_finish(self):
        cache = {
            "items": [
                self._item(
                    "A",
                    "Black Belt's Training - Prismatic Evolutions (NM) Poke Ball Holo 99/131",
                    "Poke Ball Holo",
                ),
                self._item(
                    "B",
                    "Pokemon Black Belt's Training 99/131 Prismatic Evolutions Common TCG",
                    "Poke Ball Holo",
                ),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        assert groups[0]["confidence"] == "high"

    def test_aspect_finish_does_not_bridge_different_finishes(self):
        cache = {
            "items": [
                self._item(
                    "A",
                    "Black Belt's Training - Prismatic Evolutions (NM) Poke Ball Holo 99/131",
                    "Poke Ball Holo",
                ),
                self._item(
                    "B",
                    "Pokemon Black Belt's Training 99/131 Prismatic Evolutions Common TCG",
                    "Reverse Holo",
                ),
            ]
        }
        assert find_fuzzy_duplicates(cache) == []

    def test_trusted_db_finish_still_beats_the_aspect(self):
        """DB wins the key, but a conflicting aspect requires review."""
        item = self._item("A", "Pokemon Black Belt's Training 99/131 Prismatic Evolutions", "Holo")
        inv = {"finishes": {"Reverse Holo"}, "conditions": {"NM"}}
        assert _resolve_finish(item, inv) == ("reverse_holo", "db", True)

    def test_contaminated_aspects_do_not_lend_their_finish(self):
        """Donor-cloned specifics describe a different card; their Finish is not ours."""
        item = {
            "item_id": "A",
            "title": "Pokemon Charizard 4/102 Base Set Common TCG",
            "aspects": {"Card Name": "Pikachu", "Set": "Team Rocket", "Finish": "Cosmos Holo"},
        }
        assert _resolve_finish(item, None) == ("normal", "default", False)


class TestEbayConditionDescriptor:
    def test_descriptor_fills_a_titleless_condition(self):
        item = {"item_id": "A", "title": "Pikachu - Base Set 58/102", "resolved_condition": "LP"}
        assert _resolve_condition(item, None) == ("lp", "ebay", False)

    def test_explicit_title_condition_still_wins(self):
        item = {"item_id": "A", "title": "Pikachu - Base Set (MP) 58/102", "resolved_condition": "LP"}
        value, source, _ = _resolve_condition(item, None)
        assert (value, source) == ("mp", "title")

    def test_non_grade_descriptor_is_ignored(self):
        """ "Graded" is not a grade code — it must not key a raw-card group."""
        item = {"item_id": "A", "title": "Pikachu - Base Set 58/102", "resolved_condition": "Graded"}
        assert _resolve_condition(item, None) == ("nm", "default", False)


class TestPreferredPrimary:
    """The survivor keeps its title, so the better-described listing wins."""

    def _item(self, item_id, title, price, quantity):
        return {
            "item_id": item_id,
            "title": title,
            "sku": "",
            "quantity": quantity,
            "price": price,
            "image_url": "",
            "resolved_condition": "NM",
            "aspects": {
                "Language": "English",
                "Card Name": "Basic Water Energy",
                "Set": "Scarlet & Violet Energies",
                "Card Number": "11",
                "Finish": "Cracked Ice Holo",
            },
        }

    def test_explicit_title_finish_beats_a_higher_price(self):
        cache = {
            "items": [
                self._item(
                    "cheap-but-described",
                    "Basic Water Energy - Scarlet & Violet Energies (NM) Cracked Ice Holo 11/8",
                    1.99,
                    13,
                ),
                self._item(
                    "dear-but-bare", "Pokemon Basic Water Energy 11/8 Scarlet & Violet Energies Common TCG", 9.99, 1
                ),
            ]
        }
        groups = find_fuzzy_duplicates(cache)
        assert len(groups) == 1
        assert groups[0]["preferred_primary"] == "cheap-but-described"


def test_disputed_number_listing_is_never_combined():
    """A listing whose stocked rows name a different card number than its own
    title is held out of grouping — we don't know which card ships from it."""
    items = [
        {
            "item_id": "A",
            "title": "Black Belt's Training - Prismatic Evolutions (NM) Poke Ball Holo 99/131",
            "price": 1.99,
            "quantity": 1,
            "aspects": {
                "Language": "English",
                "Card Name": "Black Belt's Training",
                "Card Number": "99",
                "Set": "Prismatic Evolutions",
                "Finish": "Poke Ball Holo",
            },
        },
        {
            "item_id": "B",
            "title": "Pokemon Black Belt's Training 99/131 Prismatic Evolutions Common TCG",
            "price": 1.99,
            "quantity": 2,
            "aspects": {
                "Language": "English",
                "Card Name": "Black Belt's Training",
                "Card Number": "99",
                "Set": "Prismatic Evolutions",
                "Finish": "Poke Ball Holo",
            },
        },
    ]
    inventory = {
        "B": {
            "card_name": "Black Belt's Training",
            "set_name": "Prismatic Evolutions",
            "card_number": "97",
            "conditions": {"NM"},
            "finishes": {"Poke Ball Holo"},
        }
    }
    assert _identity_key(items[1], inventory["B"]) == (None, "disputed")
    assert find_fuzzy_duplicates({"items": items}, inventory) == []
