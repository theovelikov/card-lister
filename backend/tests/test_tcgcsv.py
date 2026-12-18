import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.price_enrichment import _resolve_price_entry
from app.services.tcgcsv_api import (
    _extract_variant_prefix,
    _group_name_part,
    _index_products_and_prices,
    _names_compatible,
    _pick_best_price,
    _store_exclusive_prefix,
    find_group_id,
    find_mtg_group_id,
    find_secondary_group_ids,
    product_id_from_url,
)


class TestNamesCompatible:
    def test_rejects_battle_styles_vs_battle_stadium(self):
        assert not _names_compatible("Battle Styles", "EX Battle Stadium")

    def test_accepts_battle_styles_correct_group(self):
        assert _names_compatible("Battle Styles", "SWSH05: Battle Styles")

    def test_accepts_diamond_pearl(self):
        assert _names_compatible("Diamond & Pearl", "Diamond and Pearl")

    def test_accepts_containment(self):
        assert _names_compatible("151", "SV: Scarlet & Violet 151")

    def test_rejects_shiny_vault_vs_parent(self):
        assert not _names_compatible("Shining Fates Shiny Vault", "Shining Fates")


# ---------------------------------------------------------------------------
# _group_name_part
# ---------------------------------------------------------------------------


class TestGroupNamePart:
    def test_multiple_colons_takes_last(self):
        assert _group_name_part("SWSH12: TG: Silver Tempest TG") == "silver tempest tg"


# ---------------------------------------------------------------------------
# _extract_variant_prefix
# ---------------------------------------------------------------------------


class TestExtractVariantPrefix:
    def test_poke_ball_pattern(self):
        assert _extract_variant_prefix("Umbreon (Poke Ball Pattern)") == "Poke Ball"

    def test_cosmo_holo_typo_normalized(self):
        """TCGPlayer uses 'Cosmo Holo' (no 's') for some products."""
        assert _extract_variant_prefix("Larry's Komala - 175/217 (Cosmo Holo)") == "Cosmos"

    def test_bare_reverse_holofoil_returns_none(self):
        # Bare "(Reverse Holofoil)" duplicates the subtype name; it is not a
        # variant family, so there is no prefix to glue onto the subtype key.
        assert _extract_variant_prefix("Card (Reverse Holofoil)") is None

    def test_no_parentheses(self):
        assert _extract_variant_prefix("Pikachu") is None

    def test_unown_letter_returns_none(self):
        # ex10 Unown "F" → product "Unown (F)" must not become an "F" finish.
        assert _extract_variant_prefix("Unown (F)") is None

    def test_variant_with_holo_suffix_keeps_prefix(self):
        assert _extract_variant_prefix("Card (Poke Ball Holo)") == "Poke Ball"

    def test_mirror_holo_keeps_prefix(self):
        assert _extract_variant_prefix("Card (Mirror Holo)") == "Mirror"


# ---------------------------------------------------------------------------
# _pick_best_price
# ---------------------------------------------------------------------------


class TestPickBestPrice:
    def test_empty_dict_returns_none(self):
        assert _pick_best_price({}) is None

    def test_priority_order_respected(self):
        data = {
            "Reverse Holofoil": {"market": 2.00},
            "Holofoil": {"market": 5.00},
            "Normal": {"market": 1.00},
        }
        result = _pick_best_price(data)
        # Holofoil is first in SUBTYPE_PRIORITY
        assert result["market"] == 5.00

    def test_skips_entries_without_market(self):
        data = {
            "Holofoil": {"market": None},
            "Normal": {"market": 2.00},
        }
        result = _pick_best_price(data)
        assert result["market"] == 2.00

    def test_all_none_market_returns_first_value(self):
        data = {
            "Normal": {"market": None, "low": 1.00},
            "Holofoil": {"market": None, "low": 2.00},
        }
        result = _pick_best_price(data)
        # Falls through priority and "any market" checks, returns first value
        assert result is not None


# ---------------------------------------------------------------------------
# find_group_id
# ---------------------------------------------------------------------------


class TestFindGroupId:
    """Tests for the 5-strategy matching in find_group_id.

    Mocks fetch_all_groups and _get_ptcgo_code to avoid real API calls.
    """

    MOCK_GROUPS = [
        {"groupId": 100, "abbreviation": "SVI", "name": "SV01: Scarlet & Violet"},
        {"groupId": 200, "abbreviation": "OBF", "name": "SV03: Obsidian Flames"},
        {"groupId": 300, "abbreviation": "SWSH12", "name": "SWSH12: Silver Tempest"},
        {"groupId": 400, "abbreviation": "XY01", "name": "XY01: XY"},
        {"groupId": 500, "abbreviation": "", "name": "Diamond and Pearl"},
    ]

    def _patch_groups_and_codes(self, ptcgo_codes=None):
        """Return a context manager that patches both fetch_all_groups and _get_ptcgo_code."""
        from contextlib import ExitStack

        stack = ExitStack()
        stack.enter_context(patch("app.services.tcgcsv_api.fetch_all_groups", return_value=self.MOCK_GROUPS))
        codes = ptcgo_codes or {}
        stack.enter_context(patch("app.services.tcgcsv_api._get_ptcgo_code", side_effect=lambda sid: codes.get(sid)))
        return stack

    def test_override_from_set_id_to_group_id(self):
        # Use a known override entry
        result = find_group_id("cel25c", "Celebrations: Classic Collection")
        assert result == 2931

    def test_ptcgo_code_match(self):
        with self._patch_groups_and_codes({"sv3": "OBF"}):
            result = find_group_id("sv3", "Obsidian Flames")
        assert result == 200

    def test_ptcgo_code_incompatible_name_skipped(self):
        # ptcgoCode matches abbreviation but name doesn't match → should skip
        with self._patch_groups_and_codes({"bst": "SVI"}):
            result = find_group_id("bst", "Battle Styles")
        # "Battle Styles" is not compatible with "SV01: Scarlet & Violet"
        # Should fall through to other strategies
        assert result != 100

    def test_direct_abbreviation_match(self):
        with self._patch_groups_and_codes():
            result = find_group_id("swsh12", "Silver Tempest")
        assert result == 300

    def test_zero_padded_match(self):
        with self._patch_groups_and_codes():
            # "xy1" → padded to "xy01" → matches "XY01"
            result = find_group_id("xy1", "XY")
        assert result == 400

    def test_exact_name_match(self):
        with self._patch_groups_and_codes():
            result = find_group_id("unknown_id", "Diamond and Pearl")
        assert result == 500

    def test_no_match_returns_none(self):
        with self._patch_groups_and_codes():
            result = find_group_id("zzz999", "Nonexistent Set Name XYZ")
        assert result is None


# ---------------------------------------------------------------------------
# find_secondary_group_ids
# ---------------------------------------------------------------------------


class TestFindSecondaryGroupIds:
    """Tests for secondary group lookup (embedded sub-sets like Radiant Collection)."""

    MOCK_GROUPS = [
        {"groupId": 1000, "abbreviation": "LTR", "name": "BW11: Legendary Treasures"},
        {"groupId": 1001, "abbreviation": "LTRC", "name": "BW11: Legendary Treasures: Radiant Collection"},
        {"groupId": 2000, "abbreviation": "G1", "name": "G1: Generations"},
        {"groupId": 2001, "abbreviation": "G1RC", "name": "G1: Generations: Radiant Collection"},
        {"groupId": 3000, "abbreviation": "SVI", "name": "SV01: Scarlet & Violet"},
    ]

    def test_bw11_finds_radiant_collection(self):
        with patch("app.services.tcgcsv_api.fetch_all_groups", return_value=self.MOCK_GROUPS):
            result = find_secondary_group_ids("bw11", "Legendary Treasures")
        assert result == [1001]

    def test_g1_finds_radiant_collection(self):
        with patch("app.services.tcgcsv_api.fetch_all_groups", return_value=self.MOCK_GROUPS):
            result = find_secondary_group_ids("g1", "Generations")
        assert result == [2001]

    def test_no_secondary_groups_for_normal_set(self):
        with patch("app.services.tcgcsv_api.fetch_all_groups", return_value=self.MOCK_GROUPS):
            result = find_secondary_group_ids("sv1", "Scarlet & Violet")
        assert result == []


def _tcg_url(pid, slug):
    return f"https://www.tcgplayer.com/product/{pid}/pokemon-blister-exclusives-{slug}"


class TestCollisionSafePriceIndex:
    """Regression tests for the number-collision contamination bug where price
    enrichment cross-assigned URLs/prices to distinct cards sharing a normalized
    number in catch-all sets (ble/mcap)."""

    PRODUCTS = {
        "results": [
            {
                "productId": 141254,
                "name": "Meganium - 3/122 (Cosmos Holo)",
                "url": _tcg_url(141254, "meganium-3-122-cosmos-holo"),
                "extendedData": [{"name": "Number", "value": "003/122"}],
            },
            {
                "productId": 691978,
                "name": "Rayquaza - 3/17 (2006)",
                "url": _tcg_url(691978, "rayquaza-003-017-2006"),
                "extendedData": [{"name": "Number", "value": "003/017"}],
            },
            {
                "productId": 555880,
                "name": "Baxcalibur - 060/193 (Cosmos Holo)",
                "url": _tcg_url(555880, "baxcalibur-060-193-cosmos-holo"),
                "extendedData": [{"name": "Number", "value": "060/193"}],
            },
        ]
    }
    PRICES = {
        "results": [
            {"productId": 141254, "subTypeName": "Cosmos Holofoil", "marketPrice": 0.31, "lowPrice": 0.2},
            {"productId": 691978, "subTypeName": "Holofoil", "marketPrice": 10.0, "lowPrice": 8.0},
            {"productId": 555880, "subTypeName": "Cosmos Holofoil", "marketPrice": 1.99, "lowPrice": 1.0},
        ]
    }

    def _index(self):
        return _index_products_and_prices(self.PRODUCTS, self.PRICES)

    def test_detects_collision_number(self):
        idx = self._index()
        # Meganium (3/122) and Rayquaza (3/17) both normalize to "3"
        assert "3" in idx.collision_numbers
        assert "60" not in idx.collision_numbers

    def test_by_product_keeps_each_url_distinct(self):
        idx = self._index()
        assert product_id_from_url(idx.by_product["141254"]["url"]) == "141254"
        assert product_id_from_url(idx.by_product["691978"]["url"]) == "691978"
        assert idx.by_product["141254"]["market"] == 0.31
        assert idx.by_product["691978"]["market"] == 10.0

    def test_resolve_uses_own_product_for_collision(self):
        idx = self._index()
        # Meganium row must get Meganium's price/url, never Rayquaza's
        entry = _resolve_price_entry("003/122", _tcg_url(141254, "meganium-3-122-cosmos-holo"), idx)
        assert entry["market"] == 0.31
        assert product_id_from_url(entry["url"]) == "141254"

        entry2 = _resolve_price_entry("003/017", _tcg_url(691978, "rayquaza-003-017-2006"), idx)
        assert entry2["market"] == 10.0
        assert product_id_from_url(entry2["url"]) == "691978"

    def test_resolve_non_collision_uses_by_number(self):
        idx = self._index()
        entry = _resolve_price_entry("060/193", _tcg_url(555880, "baxcalibur-060-193-cosmos-holo"), idx)
        assert entry["market"] == 1.99


class TestStoreExclusivePrefix:
    def test_pokemon_center_accented(self):
        assert _store_exclusive_prefix("Magneton - 159 (Pokémon Center Exclusive)") == "Pokemon Center"

    def test_other_store_exclusive(self):
        assert _store_exclusive_prefix("Hop's Dubwool (Best Buy Exclusive)") == "Best Buy"
        assert _store_exclusive_prefix("Archeops - 051 (Fossil Museum Exclusive)") == "Fossil Museum"


class TestPrereleaseSplitByNumber:
    """Two prerelease products share number 038 and both list 'Holofoil'. Without
    the stamp prefix they collapse onto one key and the Staff price masquerades as
    the card's only Holo (the svp-38 mispricing bug)."""

    PRODUCTS = {
        "results": [
            {
                "productId": 513426,
                "name": "Togekiss - 038 (Prerelease)",
                "url": "https://www.tcgplayer.com/product/513426/togekiss-038-prerelease",
                "extendedData": [{"name": "Number", "value": "038"}],
            },
            {
                "productId": 513427,
                "name": "Togekiss - 038 (Prerelease) [Staff]",
                "url": "https://www.tcgplayer.com/product/513427/togekiss-038-prerelease-staff",
                "extendedData": [{"name": "Number", "value": "038"}],
            },
        ]
    }
    PRICES = {
        "results": [
            {"productId": 513426, "subTypeName": "Holofoil", "marketPrice": 6.09, "lowPrice": 2.37},
            {"productId": 513427, "subTypeName": "Holofoil", "marketPrice": 36.94, "lowPrice": 35.0},
        ]
    }

    def test_splits_into_distinct_subtypes(self):
        idx = _index_products_and_prices(self.PRODUCTS, self.PRICES)
        subtypes = idx.by_number["38"]["subtypes"]
        assert subtypes["Prerelease Holofoil"]["market"] == 6.09
        assert subtypes["Prerelease Staff Holofoil"]["market"] == 36.94
        assert "Holofoil" not in subtypes

    def test_headline_is_regular_not_staff(self):
        idx = _index_products_and_prices(self.PRODUCTS, self.PRICES)
        # Headline price/url must be the regular prerelease, not the pricier Staff.
        assert idx.by_number["38"]["market"] == 6.09
        assert product_id_from_url(idx.by_number["38"]["url"]) == "513426"

    def test_not_a_collision_despite_staff_bracket(self):
        # "[Staff]" must be stripped by _collision_name so the two prerelease
        # products read as the SAME card, not a number collision.
        idx = _index_products_and_prices(self.PRODUCTS, self.PRICES)
        assert "38" not in idx.collision_numbers

    def test_resolver_keeps_both_finishes_when_pinned_to_staff(self):
        # The card's stored url pins the Staff product, but both finishes must
        # remain selectable (the svp-38 "only Staff shows" bug).
        idx = _index_products_and_prices(self.PRODUCTS, self.PRICES)
        staff_url = "https://www.tcgplayer.com/product/513427/togekiss-038-prerelease-staff"
        entry = _resolve_price_entry("038", staff_url, idx)
        assert set(entry["subtypes"]) == {"Prerelease Holofoil", "Prerelease Staff Holofoil"}


class TestMirrorFoilAsPokeball:
    """SV8a Terastal Fest ex labels its Poke Ball pattern reverse holo as
    '(Mirror Foil)'. When the set also has '(Master Ball Pattern)', Mirror Foil
    resolves to Poke Ball; otherwise it stays a generic variant."""

    def _products(self, include_master: bool):
        results = [
            {
                "productId": 1,
                "name": "Bug Catching Set",
                "url": "https://www.tcgplayer.com/product/1/bug-catching-set",
                "extendedData": [{"name": "Number", "value": "150"}],
            },
            {
                "productId": 2,
                "name": "Bug Catching Set (Mirror Foil)",
                "url": "https://www.tcgplayer.com/product/2/bug-catching-set-mirror-foil",
                "extendedData": [{"name": "Number", "value": "150"}],
            },
        ]
        if include_master:
            results.append(
                {
                    "productId": 3,
                    "name": "Pikachu (Master Ball Pattern)",
                    "url": "https://www.tcgplayer.com/product/3/pikachu-master-ball",
                    "extendedData": [{"name": "Number", "value": "025"}],
                }
            )
        return {"results": results}

    def _prices(self, include_master: bool):
        results = [
            {"productId": 1, "subTypeName": "Normal", "marketPrice": 0.1, "lowPrice": 0.01},
            {"productId": 2, "subTypeName": "Holofoil", "marketPrice": 0.32, "lowPrice": 0.25},
        ]
        if include_master:
            results.append({"productId": 3, "subTypeName": "Holofoil", "marketPrice": 9.0, "lowPrice": 5.0})
        return {"results": results}

    def test_mirror_foil_becomes_pokeball_when_master_ball_present(self):
        idx = _index_products_and_prices(self._products(True), self._prices(True))
        assert set(idx.by_number["150"]["subtypes"]) == {"Normal", "Poke Ball Holofoil"}

    def test_mirror_foil_stays_generic_without_master_ball(self):
        # No Master Ball Pattern sibling -> not a poke-ball/master-ball pattern
        # set, so Mirror Foil is not reinterpreted as Poke Ball.
        idx = _index_products_and_prices(self._products(False), self._prices(False))
        assert "Poke Ball Holofoil" not in idx.by_number["150"]["subtypes"]


class TestStoreExclusiveAnchoring:
    """A card that exists as both a normal promo and a store exclusive must
    default to the normal product, with the exclusive kept as its own finish."""

    PRODUCTS = {
        "results": [
            {
                "productId": 564137,
                "name": "Pecharunt - 129",
                "url": _tcg_url(564137, "pecharunt-129"),
                "extendedData": [{"name": "Number", "value": "129"}],
            },
            {
                "productId": 573720,
                "name": "Pecharunt - 129 (Pokemon Center Exclusive)",
                "url": _tcg_url(573720, "pecharunt-129-pokemon-center-exclusive"),
                "extendedData": [{"name": "Number", "value": "129"}],
            },
            # Exclusive-only card (no normal sibling): must stay a plain base.
            {
                "productId": 695136,
                "name": "Archeops - 051 (Fossil Museum Exclusive)",
                "url": _tcg_url(695136, "archeops-051-fossil-museum-exclusive"),
                "extendedData": [{"name": "Number", "value": "051"}],
            },
        ]
    }
    PRICES = {
        "results": [
            {"productId": 564137, "subTypeName": "Holofoil", "marketPrice": 2.01, "lowPrice": 1.2},
            {"productId": 573720, "subTypeName": "Holofoil", "marketPrice": 19.69, "lowPrice": 18.5},
            {"productId": 695136, "subTypeName": "Holofoil", "marketPrice": 73.01, "lowPrice": 70.0},
        ]
    }

    def _index(self):
        return _index_products_and_prices(self.PRODUCTS, self.PRICES)

    def test_normal_plus_exclusive_is_not_a_collision(self):
        # Same card, two editions -> must NOT be treated as a cross-card collision.
        assert "129" not in self._index().collision_numbers

    def test_by_number_headline_is_normal(self):
        entry = self._index().by_number["129"]
        assert entry["market"] == 2.01
        assert product_id_from_url(entry["url"]) == "564137"

    def test_exclusive_kept_as_distinct_subtype(self):
        subtypes = self._index().by_number["129"]["subtypes"]
        assert subtypes["Holofoil"]["market"] == 2.01
        assert subtypes["Pokemon Center Holofoil"]["market"] == 19.69

    def test_resolve_normal_pinned_keeps_both_finishes(self):
        idx = self._index()
        entry = _resolve_price_entry("129", _tcg_url(564137, "pecharunt-129"), idx)
        assert entry["market"] == 2.01
        assert set(entry["subtypes"]) == {"Holofoil", "Pokemon Center Holofoil"}

    def test_resolve_no_url_defaults_to_normal_with_both_finishes(self):
        idx = self._index()
        entry = _resolve_price_entry("129", None, idx)
        assert entry["market"] == 2.01
        assert "Pokemon Center Holofoil" in entry["subtypes"]

    def test_resolve_exclusive_pinned_still_shows_exclusive(self):
        idx = self._index()
        entry = _resolve_price_entry("129", _tcg_url(573720, "pecharunt-129-pokemon-center-exclusive"), idx)
        assert entry["market"] == 19.69

    def test_exclusive_only_card_stays_plain_holofoil(self):
        # Archeops has no normal sibling -> no split, plain Holofoil base.
        subtypes = self._index().by_number["51"]["subtypes"]
        assert subtypes["Holofoil"]["market"] == 73.01
        assert not any("Fossil Museum" in k for k in subtypes)


class TestProductIdKeyedSetsNeverBlend:
    """A productId-keyed set is one row per TCGPlayer product, so a row must show
    only its own product's finishes — the EB Games Lechonk was showing the
    GameStop Lechonk's $9.00 Normal as its headline price."""

    PRODUCTS = {
        "results": [
            {
                "productId": 492049,
                "name": "Lechonk - 154/198 (GameStop Promo)",
                "url": _tcg_url(492049, "lechonk-154-198-gamestop-promo"),
                "extendedData": [{"name": "Number", "value": "154/198"}],
            },
            {
                "productId": 499365,
                "name": "Lechonk - 154/198 (EB Games Promo)",
                "url": _tcg_url(499365, "lechonk-154-198-eb-games-promo"),
                "extendedData": [{"name": "Number", "value": "154/198"}],
            },
        ]
    }
    PRICES = {
        "results": [
            {"productId": 492049, "subTypeName": "Normal", "marketPrice": 9.0},
            {"productId": 499365, "subTypeName": "Reverse Holofoil", "marketPrice": 66.19},
        ]
    }

    def test_catchall_row_shows_only_its_own_product(self):
        idx = _index_products_and_prices(self.PRODUCTS, self.PRICES)
        url = _tcg_url(499365, "lechonk-154-198-eb-games-promo")
        entry = _resolve_price_entry("154/198", url, idx, "mcap")
        assert set(entry["subtypes"]) == {"Reverse Holofoil"}
        assert entry["market"] == 66.19

    def test_normal_set_still_aggregates(self):
        # Same data without the productId-keyed set_id keeps the old behavior.
        idx = _index_products_and_prices(self.PRODUCTS, self.PRICES)
        url = _tcg_url(499365, "lechonk-154-198-eb-games-promo")
        entry = _resolve_price_entry("154/198", url, idx, "sv2")
        assert "Normal" in entry["subtypes"]


class TestPeelableDittoSplit:
    """Pokemon GO's peel-off Ditto chase cards are separate products sharing the
    base card's number. Both list a plain "Reverse Holofoil" subtype, so without
    their own prefix the $13.78 Ditto overwrote Numel's real $0.33 reverse holo
    (and stole the headline url, which then re-pinned enrichment to the Ditto)."""

    PRODUCTS = {
        "results": [
            {
                "productId": 276947,
                "name": "Numel",
                "url": _tcg_url(276947, "pokemon-go-numel"),
                "extendedData": [{"name": "Number", "value": "013/078"}],
            },
            {
                "productId": 277791,
                "name": "Numel (Peelable Ditto)",
                "url": _tcg_url(277791, "pokemon-go-numel-peelable-ditto"),
                "extendedData": [{"name": "Number", "value": "013/078"}],
            },
        ]
    }
    PRICES = {
        "results": [
            {"productId": 276947, "subTypeName": "Normal", "marketPrice": 0.16},
            {"productId": 276947, "subTypeName": "Reverse Holofoil", "marketPrice": 0.33},
            {"productId": 277791, "subTypeName": "Reverse Holofoil", "marketPrice": 13.78},
        ]
    }

    def _index(self):
        return _index_products_and_prices(self.PRODUCTS, self.PRICES)

    def test_base_reverse_holo_is_not_overwritten(self):
        subtypes = self._index().by_number["13"]["subtypes"]
        assert subtypes["Reverse Holofoil"]["market"] == 0.33
        assert subtypes["Peelable Ditto Reverse Holofoil"]["market"] == 13.78

    def test_headline_url_stays_on_the_base_product(self):
        entry = self._index().by_number["13"]
        assert product_id_from_url(entry["url"]) == "276947"

    def test_base_product_wins_a_duplicated_finish_slot(self):
        # TCGPlayer also carries redundant duplicates of a finish the base
        # product already sells. Whichever the price feed lists last must not
        # decide the price: the plain product wins either ordering.
        products = {
            "results": [
                {
                    "productId": 86835,
                    "name": "Lotad",
                    "url": _tcg_url(86835, "lotad"),
                    "extendedData": [{"name": "Number", "value": "55/100"}],
                },
                {
                    "productId": 498051,
                    "name": "Lotad - 055/100 (EX Crystal Guardians Reverse Holofoil)",
                    "url": _tcg_url(498051, "lotad-055-100-reverse-holofoil"),
                    "extendedData": [{"name": "Number", "value": "55/100"}],
                },
            ]
        }
        base_rh = {"productId": 86835, "subTypeName": "Reverse Holofoil", "marketPrice": 13.69}
        dupe_rh = {"productId": 498051, "subTypeName": "Reverse Holofoil", "marketPrice": 23.18}
        normal = {"productId": 86835, "subTypeName": "Normal", "marketPrice": 0.88}
        for order in ([normal, base_rh, dupe_rh], [normal, dupe_rh, base_rh]):
            entry = _index_products_and_prices(products, {"results": order}).by_number["55"]
            assert entry["subtypes"]["Reverse Holofoil"]["market"] == 13.69
            assert product_id_from_url(entry["url"]) == "86835"

    def test_ditto_pinned_row_recovers_the_full_finish_set(self):
        # A row whose url was poisoned by the old collision must not collapse to
        # the Ditto product alone — it keeps every finish of the real card.
        idx = self._index()
        entry = _resolve_price_entry("13", _tcg_url(277791, "pokemon-go-numel-peelable-ditto"), idx)
        assert entry["subtypes"]["Reverse Holofoil"]["market"] == 0.33
        assert entry["market"] == 0.16


# ---------------------------------------------------------------------------
# Magic: The Gathering (category 1)
# ---------------------------------------------------------------------------


class TestFindMtgGroupId:
    MOCK_GROUPS = [
        {"groupId": 23312, "abbreviation": "LCI", "name": "The Lost Caverns of Ixalan"},
        {"groupId": 23316, "abbreviation": "LCC", "name": "Commander: The Lost Caverns of Ixalan"},
        {"groupId": 2715, "abbreviation": "LIST", "name": "The List Reprints"},
        {"groupId": 2770, "abbreviation": "PPKHM", "name": "Promo Pack: Kaldheim"},
        {"groupId": 2809, "abbreviation": "2XM", "name": "Double Masters"},
        {"groupId": 999, "abbreviation": "", "name": "Unabbreviated Set"},
    ]

    def _find(self, set_id: str, set_name: str = ""):
        with patch("app.services.tcgcsv_api.fetch_all_mtg_groups", return_value=self.MOCK_GROUPS):
            return find_mtg_group_id(set_id, set_name)

    def test_matches_set_code_to_group_abbreviation(self):
        assert self._find("lci", "The Lost Caverns of Ixalan") == 23312

    def test_does_not_confuse_a_set_with_its_commander_sibling(self):
        assert self._find("lcc", "Commander: The Lost Caverns of Ixalan") == 23316

    def test_matches_on_name_when_the_code_does_not(self):
        assert self._find("xyz", "Unabbreviated Set") == 999

    def test_the_list_resolves_through_the_alias(self):
        assert self._find("plst", "The List") == 2715

    def test_token_set_prices_against_its_parent_group(self):
        # TCGplayer sells the physical double-sided token inside the parent set.
        assert self._find("t2xm", "Double Masters Tokens") == 2809

    def test_promo_set_resolves_to_the_promo_pack_group(self):
        assert self._find("pkhm", "Kaldheim Promos") == 2770

    def test_unknown_set_returns_none_so_the_caller_keeps_the_seed(self):
        assert self._find("nope", "Not A Real Set") is None


class TestVariantPrefixesDisabled:
    """MTG product names must not pick up Pokemon pattern/stamp prefixes."""

    PRODUCTS = {
        "results": [
            {
                "productId": 1,
                "name": "Mirror Shield (Prerelease)",
                "url": "https://www.tcgplayer.com/product/1",
                "extendedData": [{"name": "Number", "value": "262"}],
            }
        ]
    }
    PRICES = {"results": [{"productId": 1, "subTypeName": "Normal", "marketPrice": 0.13}]}

    def test_pokemon_indexing_prefixes_the_subtype(self):
        idx = _index_products_and_prices(self.PRODUCTS, self.PRICES)
        assert list(idx.by_product["1"]["subtypes"]) == ["Prerelease Normal"]

    def test_mtg_indexing_leaves_the_subtype_verbatim(self):
        idx = _index_products_and_prices(self.PRODUCTS, self.PRICES, variant_prefixes=False)
        assert list(idx.by_product["1"]["subtypes"]) == ["Normal"]
        assert list(idx.by_number["262"]["subtypes"]) == ["Normal"]
