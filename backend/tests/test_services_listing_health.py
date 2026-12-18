"""Tests for listing health scoring and fix application."""

import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.cache_store import JsonCacheFile
from app.services.ebay_export import build_aspects
from app.services.listing_health import (
    _detect_title_fluff,
    _score_age,
    _score_photos,
    _score_price,
    _score_specifics,
    _score_title,
    benchmarks_for,
    classify_diagnosis,
    compute_health_score,
    resolve_display_condition,
)
from tests.conftest import _make_card

# ---------------------------------------------------------------------------
# _score_age
# ---------------------------------------------------------------------------


class TestScoreAge:
    def test_fresh_listing(self):
        assert _score_age(0) == 100.0

    def test_30_days(self):
        assert _score_age(30) == 100.0

    def test_75_days(self):
        assert 40.0 < _score_age(75) < 60.0

    def test_120_days(self):
        assert _score_age(120) == 0.0

    def test_beyond_120_days(self):
        assert _score_age(200) == 0.0

    def test_linear_midpoint(self):
        score = _score_age(75)
        assert round(score, 1) == 50.0


# ---------------------------------------------------------------------------
# _score_specifics
# ---------------------------------------------------------------------------


class TestScoreSpecifics:
    def test_no_card_all_aspects(self):
        aspects = {
            k: "v"
            for k in [
                "Game",
                "Card Name",
                "Card Number",
                "Set",
                "Language",
                "Manufacturer",
                "Finish",
                "Graded",
                "Rarity",
                "Year Manufactured",
                "Type",
                "Card Type",
                "HP",
                "Artist",
                "Supertype",
                "Series",
            ]
        }
        score, filled, expected = _score_specifics(aspects, None)
        assert score == 100.0
        assert filled == 16
        assert expected == 16

    def test_no_card_no_aspects(self):
        score, filled, _expected = _score_specifics({}, None)
        assert score == 0.0
        assert filled == 0

    def test_with_card_full_match(self):
        card = _make_card()
        ideal = build_aspects(card, "Normal")
        flat = {k: v[0] for k, v in ideal.items()}
        score, filled, expected = _score_specifics(flat, card)
        assert score == 100.0
        assert filled == expected

    def test_with_card_no_aspects(self):
        card = _make_card()
        score, filled, expected = _score_specifics({}, card)
        assert score == 0.0
        assert filled == 0
        assert expected > 0

    def test_with_card_partial_aspects(self):
        card = _make_card()
        partial = {"Game": "Pokémon TCG", "Card Name": "Pikachu", "Set": "Base Set"}
        score, filled, _expected = _score_specifics(partial, card)
        assert 0 < score < 100
        assert filled == 3

    def test_empty_aspect_values_not_counted(self):
        card = _make_card()
        aspects = {"Game": "Pokémon TCG", "Card Name": "", "Set": "Base Set"}
        _score, filled, _ = _score_specifics(aspects, card)
        assert filled == 2

    def test_trainer_card_fewer_expected(self):
        card = _make_card(types=[], hp="", supertype="Trainer")
        ideal = build_aspects(card, "Normal")
        assert "HP" not in ideal
        assert "Type" not in ideal


# ---------------------------------------------------------------------------
# _score_title
# ---------------------------------------------------------------------------


class TestScoreTitle:
    def test_empty_title(self):
        assert _score_title("", None) == 0.0

    def test_broken_title_format(self):
        assert _score_title("- (Base Set) Pikachu 25/102", None) == 0.0

    def test_short_title_no_card(self):
        score = _score_title("Pikachu NM", None)
        assert score < 50

    def test_long_title_no_card(self):
        score = _score_title("A" * 65, None)
        assert score >= 60

    def test_with_card_all_keywords(self):
        card = _make_card(name="Pikachu", number="25", set_name="Base Set", rarity="Common")
        title = "Pikachu 25/102 Base Set Common Pokemon TCG NM Holo Rare Vintage Card"
        score = _score_title(title, card)
        assert score == 100.0

    def test_with_card_no_keywords(self):
        card = _make_card(name="Pikachu", number="25", set_name="Base Set", rarity="Common")
        title = "Pokemon Trading Card Game Excellent Condition Foil"
        score = _score_title(title, card)
        assert score < 50

    def test_with_card_partial_keywords(self):
        card = _make_card(name="Pikachu", number="25", set_name="Base Set", rarity="Common")
        title = "Pikachu Base Set Pokemon TCG Near Mint Excellent"
        score = _score_title(title, card)
        assert 40 < score < 80

    def test_case_insensitive(self):
        card = _make_card(name="Pikachu", number="25", set_name="Base Set", rarity="Common")
        title = "pikachu 25/102 base set common pokemon tcg nm holo rare vintage card"
        score = _score_title(title, card)
        assert score == 100.0


# ---------------------------------------------------------------------------
# _score_photos
# ---------------------------------------------------------------------------


class TestScorePhotos:
    def test_no_photos(self):
        assert _score_photos(None) == 0.0
        assert _score_photos([]) == 0.0

    def test_one_photo(self):
        assert _score_photos(["url1"]) == 33.0

    def test_two_photos(self):
        assert _score_photos(["url1", "url2"]) == 66.0

    def test_four_or_more(self):
        assert _score_photos(["u1", "u2", "u3", "u4"]) == 100.0
        assert _score_photos(["u1", "u2", "u3", "u4", "u5"]) == 100.0


# ---------------------------------------------------------------------------
# _score_price (Phase A — market-anchored price alignment)
# ---------------------------------------------------------------------------


class TestScorePrice:
    def test_no_info_is_neutral(self):
        score, issue = _score_price(None)
        assert score == 50.0
        assert issue is None

    def test_no_target_is_neutral(self):
        score, issue = _score_price({"direction": "unknown", "target_price": None})
        assert score == 50.0
        assert issue is None

    def test_correct_price_is_full(self):
        score, issue = _score_price({"direction": "correct", "target_price": 10.0, "difference": 0.0})
        assert score == 100.0
        assert issue is None

    def test_underpriced_is_full(self):
        score, issue = _score_price({"direction": "underpriced", "target_price": 10.0, "difference": -2.0})
        assert score == 100.0
        assert issue is None

    def test_overpriced_penalised_and_flags_issue(self):
        # 50% over the $10 target -> 100 - 50*4 clamped to 0.
        score, issue = _score_price({"direction": "overpriced", "target_price": 10.0, "difference": 5.0})
        assert score == 0.0
        assert issue is not None and issue["type"] == "price_high"
        assert issue["severity"] == "high"

    def test_slightly_overpriced_keeps_partial_score(self):
        # 5% over -> 100 - 5*4 = 80, low severity.
        score, issue = _score_price({"direction": "overpriced", "target_price": 10.0, "difference": 0.5})
        assert score == 80.0
        assert issue["severity"] == "low"

    def test_overpriced_issue_surfaces_in_health(self):
        card = _make_card()
        ideal = build_aspects(card, "Normal")
        flat = {k: v[0] for k, v in ideal.items()}
        item = {
            "title": "Pikachu 25/102 Base Set Common Pokemon TCG NM Normal",
            "aspects": flat,
            "image_urls": ["u1", "u2", "u3", "u4"],
        }
        price_info = {"direction": "overpriced", "target_price": 10.0, "difference": 5.0}
        result = compute_health_score(item, card, age_days=0, price_info=price_info)
        assert any(i["type"] == "price_high" for i in result["issues"])


# ---------------------------------------------------------------------------
# Title fluff (Phase C)
# ---------------------------------------------------------------------------


class TestTitleFluff:
    def test_detects_common_fluff(self):
        found = _detect_title_fluff("Pikachu L@@K WOW Base Set!!!")
        assert "L@@K" in found
        assert any(t.upper() == "WOW" for t in found)

    def test_clean_title_has_no_fluff(self):
        assert _detect_title_fluff("Pikachu 25/102 Base Set Common Pokemon TCG NM") == []

    def test_fluff_lowers_title_score(self):
        card = _make_card(name="Pikachu", number="25", set_name="Base Set", rarity="Common")
        clean = "Pikachu 25/102 Base Set Common Pokemon TCG NM Holo Rare Card"
        spammy = "Pikachu 25/102 Base Set Common Pokemon TCG NM L@@K WOW!!!"
        assert _score_title(spammy, card) < _score_title(clean, card)

    def test_fluff_issue_emitted(self):
        card = _make_card()
        item = {
            "title": "Pikachu 25/102 Base Set Common Pokemon TCG NM L@@K WOW!!!",
            "aspects": {},
            "image_urls": ["u1", "u2"],
        }
        result = compute_health_score(item, card, age_days=0)
        assert any(i["type"] == "title_fluff" for i in result["issues"])


# ---------------------------------------------------------------------------
# Segment-aware benchmarks (Phase D)
# ---------------------------------------------------------------------------


class TestBenchmarksFor:
    def test_graded_relaxes_cutoffs(self):
        b = benchmarks_for(is_graded=True, price=500.0)
        assert b["impressions_min"] < 50
        assert b["ctr_problem"] < 1.0
        assert b["conv_problem"] < 1.0

    def test_high_value_relaxes_cutoffs(self):
        assert benchmarks_for(is_graded=False, price=80.0)["ctr_problem"] < 1.0

    def test_cheap_common_tightens_cutoffs(self):
        b = benchmarks_for(is_graded=False, price=2.0)
        assert b["impressions_min"] > 50
        assert b["conv_problem"] > 1.0

    def test_mid_price_uses_defaults(self):
        b = benchmarks_for(is_graded=False, price=15.0)
        assert b["ctr_problem"] == 1.0
        assert b["impressions_min"] == 50

    def test_segment_changes_diagnosis(self):
        # A graded slab with weak CTR that a $3 common would be flagged for...
        m = {"impressions_total": 40, "ctr": 0.8, "views": 1, "watchers": 0, "quantity_sold": 0}
        common = benchmarks_for(is_graded=False, price=3.0)
        graded = benchmarks_for(is_graded=True, price=300.0)
        # 40 impressions: below the common's tightened 75 floor (visibility), but
        # above the graded slab's relaxed 25 floor — so the slab isn't mis-flagged
        # as a visibility problem at the same numbers.
        assert classify_diagnosis(m, common) == "VISIBILITY_PROBLEM"
        assert classify_diagnosis(m, graded) != "VISIBILITY_PROBLEM"


# ---------------------------------------------------------------------------
# compute_health_score
# ---------------------------------------------------------------------------


class TestComputeHealthScore:
    def _item(self, **overrides):
        defaults = {
            "title": "Pikachu 25/102 Base Set Common Pokemon TCG NM Normal",
            "aspects": {},
            "image_urls": ["u1", "u2", "u3", "u4"],
        }
        defaults.update(overrides)
        return defaults

    def test_perfect_score(self):
        card = _make_card()
        ideal = build_aspects(card, "Normal")
        flat = {k: v[0] for k, v in ideal.items()}
        item = self._item(aspects=flat)
        result = compute_health_score(item, card, age_days=0)
        assert result["health_score"] >= 90
        assert result["issues"] == []

    def test_zero_aspects_below_70(self):
        card = _make_card()
        item = self._item(aspects={})
        result = compute_health_score(item, card, age_days=0)
        assert result["health_score"] < 70
        assert any(i["type"] == "missing_specifics" for i in result["issues"])

    def test_stale_listing_issue(self):
        card = _make_card()
        ideal = build_aspects(card, "Normal")
        flat = {k: v[0] for k, v in ideal.items()}
        item = self._item(aspects=flat)
        result = compute_health_score(item, card, age_days=100)
        assert any(i["type"] == "stale" for i in result["issues"])

    def test_aging_listing_issue(self):
        card = _make_card()
        ideal = build_aspects(card, "Normal")
        flat = {k: v[0] for k, v in ideal.items()}
        item = self._item(aspects=flat)
        result = compute_health_score(item, card, age_days=65)
        assert any(i["type"] == "aging" for i in result["issues"])

    def test_single_photo_issue(self):
        card = _make_card()
        item = self._item(image_urls=["u1"])
        result = compute_health_score(item, card, age_days=0)
        assert any(i["type"] == "single_photo" for i in result["issues"])

    def test_broken_title_issue(self):
        card = _make_card()
        item = self._item(title="- (Base Set) 25/102")
        result = compute_health_score(item, card, age_days=0)
        assert any(i["type"] == "title_broken" for i in result["issues"])

    def test_short_title_issue(self):
        card = _make_card()
        item = self._item(title="Pikachu NM")
        result = compute_health_score(item, card, age_days=0)
        assert any(i["type"] == "title_short" for i in result["issues"])

    def test_has_fix_available_with_missing_specifics(self):
        card = _make_card()
        item = self._item(aspects={})
        result = compute_health_score(item, card, age_days=0)
        assert result["has_fix_available"] is True

    def test_no_fix_without_card(self):
        item = self._item(aspects={})
        result = compute_health_score(item, None, age_days=0)
        assert result["has_fix_available"] is False

    def test_no_fix_when_perfect(self):
        card = _make_card()
        ideal = build_aspects(card, "Normal")
        flat = {k: v[0] for k, v in ideal.items()}
        item = self._item(
            aspects=flat,
            title="Pikachu 25/102 Base Set Common Pokemon TCG NM Normal",
        )
        result = compute_health_score(item, card, age_days=0)
        assert result["has_fix_available"] is False

    def test_image_url_fallback(self):
        item = {"title": "X", "image_url": "single.jpg"}
        result = compute_health_score(item, None, age_days=0)
        assert result["photo_count"] == 1

    def test_aspects_filled_count(self):
        card = _make_card()
        aspects = {"Game": "Pokémon TCG", "Card Name": "Pikachu"}
        item = self._item(aspects=aspects)
        result = compute_health_score(item, card, age_days=0)
        assert result["aspects_filled"] == 2
        assert result["aspects_expected"] > 2

    def test_weighted_score_components(self):
        item = self._item(
            aspects={},
            title="",
            image_urls=[],
        )
        result = compute_health_score(item, None, age_days=120)
        assert result["health_score"] == round(50.0 * 0.10)


# ---------------------------------------------------------------------------
# Condition mismatch detection
# ---------------------------------------------------------------------------


class TestConditionMismatch:
    def _item(self, **overrides):
        defaults = {
            "item_id": "111",
            "title": "Pikachu 25/102 Base Set Common Pokemon TCG NM Normal",
            "aspects": {},
            "image_urls": ["u1", "u2", "u3", "u4"],
        }
        defaults.update(overrides)
        return defaults

    def test_title_nm_but_card_is_lp(self):
        card = _make_card()
        inv_lookup = {"111": {"condition": "LP"}}
        item = self._item(title="Pikachu 25/102 Base Set NM Normal")
        result = compute_health_score(item, card, age_days=0, inv_lookup=inv_lookup)
        assert any(i["type"] == "condition_mismatch" for i in result["issues"])
        assert any("NM" in i["detail"] and "LP" in i["detail"] for i in result["issues"])

    def test_title_nm_card_is_mp(self):
        card = _make_card()
        inv_lookup = {"111": {"condition": "MP"}}
        item = self._item(title="Pokemon Pikachu (NM) Holo Base Set")
        result = compute_health_score(item, card, age_days=0, inv_lookup=inv_lookup)
        assert any(i["type"] == "condition_mismatch" for i in result["issues"])

    def test_no_mismatch_when_matching(self):
        card = _make_card()
        inv_lookup = {"111": {"condition": "NM"}}
        item = self._item(title="Pikachu 25/102 Base Set NM Normal")
        result = compute_health_score(item, card, age_days=0, inv_lookup=inv_lookup)
        assert not any(i["type"] == "condition_mismatch" for i in result["issues"])

    def test_no_mismatch_without_inv_lookup(self):
        card = _make_card()
        item = self._item(title="Pikachu 25/102 Base Set NM Normal")
        result = compute_health_score(item, card, age_days=0)
        assert not any(i["type"] == "condition_mismatch" for i in result["issues"])

    def test_no_mismatch_when_no_condition_in_title(self):
        card = _make_card()
        inv_lookup = {"111": {"condition": "LP"}}
        item = self._item(title="Pikachu 25/102 Base Set Pokemon TCG Normal")
        result = compute_health_score(item, card, age_days=0, inv_lookup=inv_lookup)
        assert not any(i["type"] == "condition_mismatch" for i in result["issues"])

    def test_bare_hp_not_flagged(self):
        """HP in title like '60 HP' is a stat, not condition — should not flag."""
        card = _make_card()
        inv_lookup = {"111": {"condition": "NM"}}
        item = self._item(title="Pikachu 25/102 Base Set 60 HP NM Normal")
        result = compute_health_score(item, card, age_days=0, inv_lookup=inv_lookup)
        assert not any(i["type"] == "condition_mismatch" for i in result["issues"])

    def test_parenthesized_hp_condition_flagged(self):
        """(HP) in title is an explicit condition — should flag if mismatched."""
        card = _make_card()
        inv_lookup = {"111": {"condition": "NM"}}
        item = self._item(title="Pikachu 25/102 Base Set (HP) Normal")
        result = compute_health_score(item, card, age_days=0, inv_lookup=inv_lookup)
        assert any(i["type"] == "condition_mismatch" for i in result["issues"])

    def test_condition_mismatch_sets_has_fix_available(self):
        card = _make_card()
        ideal = build_aspects(card, "Normal")
        flat = {k: v[0] for k, v in ideal.items()}
        inv_lookup = {"111": {"condition": "LP"}}
        item = self._item(
            aspects=flat,
            title="Pikachu 25/102 Base Set Common Pokemon TCG NM Normal",
        )
        result = compute_health_score(item, card, age_days=0, inv_lookup=inv_lookup)
        assert result["has_fix_available"] is True

    def test_condition_mismatch_severity_is_high(self):
        card = _make_card()
        inv_lookup = {"111": {"condition": "LP"}}
        item = self._item(title="Pikachu 25/102 Base Set NM Normal")
        result = compute_health_score(item, card, age_days=0, inv_lookup=inv_lookup)
        mismatch = next(i for i in result["issues"] if i["type"] == "condition_mismatch")
        assert mismatch["severity"] == "high"


# ---------------------------------------------------------------------------
# Health cache invalidation
# ---------------------------------------------------------------------------


class TestHealthCacheInvalidation:
    def test_apply_fixes_clears_cache(self, tmp_path):
        cache_file = tmp_path / "listing_health_cache.json"
        cache_file.write_text(json.dumps({"items": [], "scanned_at": 0}))

        with (
            patch("app.services.listing_health.repair._CACHE_FILE", JsonCacheFile(cache_file)),
            patch("app.services.listing_health.repair.revise_listing", new_callable=AsyncMock) as mock_revise,
        ):
            mock_revise.return_value = {"status": "revised"}

            import asyncio

            from app.services.listing_health import apply_fixes

            result = asyncio.run(
                apply_fixes(
                    [
                        {"item_id": "123", "title": "New Title", "specifics": {"Game": "Pokémon TCG"}},
                    ]
                )
            )

            assert result["applied"] == 1
            assert not cache_file.exists()

    def test_apply_fixes_merges_existing_aspects(self, tmp_path):
        """ROOT CAUSE: eBay replaces ItemSpecifics entirely — we must send ALL."""
        cache_file = tmp_path / "listing_health_cache.json"
        cache_file.write_text(json.dumps({"items": [], "scanned_at": 0}))

        with (
            patch("app.services.listing_health.repair._CACHE_FILE", JsonCacheFile(cache_file)),
            patch("app.services.listing_health.repair.load_cache") as mock_load,
            patch("app.services.listing_health.repair.revise_listing", new_callable=AsyncMock) as mock_revise,
        ):
            mock_load.return_value = {
                "items": [
                    {
                        "item_id": "123",
                        "aspects": {
                            "Game": "Pokémon TCG",
                            "Card Name": "Pikachu",
                            "Card Number": "25/102",
                            "Set": "Base Set",
                            "Language": "English",
                            "Manufacturer": "The Pokemon Company International",
                            "Finish": "Normal",
                            "Graded": "No",
                        },
                    }
                ],
            }
            mock_revise.return_value = {"status": "revised"}

            import asyncio

            from app.services.listing_health import apply_fixes

            asyncio.run(
                apply_fixes(
                    [
                        {"item_id": "123", "specifics": {"Rarity": "Common", "HP": "60"}},
                    ]
                )
            )

            call_kwargs = mock_revise.call_args[1]
            sent_specifics = call_kwargs["item_specifics"]
            assert sent_specifics["Game"] == "Pokémon TCG"
            assert sent_specifics["Card Name"] == "Pikachu"
            assert sent_specifics["Rarity"] == "Common"
            assert sent_specifics["HP"] == "60"
            assert len(sent_specifics) == 10

    def test_apply_fixes_new_specifics_override_existing(self, tmp_path):
        cache_file = tmp_path / "listing_health_cache.json"
        cache_file.write_text(json.dumps({"items": [], "scanned_at": 0}))

        with (
            patch("app.services.listing_health.repair._CACHE_FILE", JsonCacheFile(cache_file)),
            patch("app.services.listing_health.repair.load_cache") as mock_load,
            patch("app.services.listing_health.repair.revise_listing", new_callable=AsyncMock) as mock_revise,
        ):
            mock_load.return_value = {
                "items": [{"item_id": "123", "aspects": {"Finish": "Normal", "Game": "Pokémon TCG"}}],
            }
            mock_revise.return_value = {"status": "revised"}

            import asyncio

            from app.services.listing_health import apply_fixes

            asyncio.run(
                apply_fixes(
                    [
                        {"item_id": "123", "specifics": {"Finish": "Holo"}},
                    ]
                )
            )

            sent = mock_revise.call_args[1]["item_specifics"]
            assert sent["Finish"] == "Holo"
            assert sent["Game"] == "Pokémon TCG"

    def test_apply_fixes_no_cache_sends_only_new_specifics(self, tmp_path):
        cache_file = tmp_path / "listing_health_cache.json"
        cache_file.write_text(json.dumps({"items": [], "scanned_at": 0}))

        with (
            patch("app.services.listing_health.repair._CACHE_FILE", JsonCacheFile(cache_file)),
            patch("app.services.listing_health.repair.load_cache") as mock_load,
            patch("app.services.listing_health.repair.revise_listing", new_callable=AsyncMock) as mock_revise,
        ):
            mock_load.return_value = None
            mock_revise.return_value = {"status": "revised"}

            import asyncio

            from app.services.listing_health import apply_fixes

            asyncio.run(
                apply_fixes(
                    [
                        {"item_id": "123", "specifics": {"Rarity": "Common"}},
                    ]
                )
            )

            sent = mock_revise.call_args[1]["item_specifics"]
            assert sent == {"Rarity": "Common"}

    def test_apply_fixes_keeps_cache_on_all_errors(self, tmp_path):
        cache_file = tmp_path / "listing_health_cache.json"
        cache_file.write_text(json.dumps({"items": [], "scanned_at": 0}))

        with (
            patch("app.services.listing_health.repair._CACHE_FILE", JsonCacheFile(cache_file)),
            patch("app.services.listing_health.repair.revise_listing", new_callable=AsyncMock) as mock_revise,
        ):
            mock_revise.return_value = {"status": "error", "error": "eBay timeout"}

            import asyncio

            from app.services.listing_health import apply_fixes

            result = asyncio.run(
                apply_fixes(
                    [
                        {"item_id": "123", "specifics": {"Game": "Pokémon TCG"}},
                    ]
                )
            )

            assert result["applied"] == 0
            assert cache_file.exists()


# ---------------------------------------------------------------------------
# resolve_display_condition
# ---------------------------------------------------------------------------


class TestResolveDisplayCondition:
    def test_graded_by_condition_id(self):
        assert resolve_display_condition({"condition_id": 2750}, {}) == "Graded"

    def test_graded_by_aspect(self):
        assert resolve_display_condition({"aspects": {"Graded": "Yes"}}, {}) == "Graded"

    def test_graded_by_title_company(self):
        assert resolve_display_condition({"title": "Charizard PSA 10 Base Set"}, {}) == "Graded"

    def test_resolved_condition_wins(self):
        assert resolve_display_condition({"resolved_condition": "LP"}, {}) == "LP"

    def test_inventory_lookup(self):
        item = {"item_id": "111"}
        assert resolve_display_condition(item, {"111": {"condition": "MP"}}) == "MP"

    def test_sku_pattern(self):
        assert resolve_display_condition({"sku": "PKMN-charizard-HP-holo"}, {}) == "HP"

    def test_title_fallback(self):
        assert resolve_display_condition({"title": "Pikachu (DMG) Base Set"}, {}) == "DMG"

    def test_default_nm(self):
        assert resolve_display_condition({"title": "Pikachu Base Set"}, {}) == "NM"

    def test_graded_takes_precedence_over_condition(self):
        item = {"condition_id": 2750, "sku": "PKMN-charizard-NM-holo"}
        assert resolve_display_condition(item, {}) == "Graded"


# ---------------------------------------------------------------------------
# run_health_audit: Optimize requires a card match
# ---------------------------------------------------------------------------


class TestOptimizeRequiresCardMatch:
    """Optimize regenerates title/specifics from the matched card — a listing
    with no match (lot, sealed, non-Pokémon) can never produce changes, so its
    recommended action must be downgraded instead of offering a dead button."""

    def _run_audit(self, mem_db, monkeypatch, tmp_path, *, match):
        import app.services.listing_health.audit as audit

        monkeypatch.setattr(
            audit,
            "load_cache",
            lambda: {"items": [{"item_id": "1", "title": "Tinder Hot Pink Beanie", "price": 5.0, "aspects": {}}]},
        )
        monkeypatch.setattr(audit, "_build_inventory_lookup", dict)
        monkeypatch.setattr(audit, "get_connection", lambda: mem_db)
        monkeypatch.setattr(audit, "_load_price_audit_map", dict)
        monkeypatch.setattr(audit.metrics_db, "get_latest_per_item", dict)
        monkeypatch.setattr(audit, "match_listing_to_card", lambda *a, **k: match)
        monkeypatch.setattr(
            audit,
            "compute_performance_score",
            lambda *a, **k: {"diagnosis": "CLICK_PROBLEM", "recommended_action": "optimize", "severity": 5},
        )
        monkeypatch.setattr(audit, "_CACHE_FILE", JsonCacheFile(tmp_path / "health.json"))
        return audit.run_health_audit()["items"][0]

    def test_unmatched_listing_downgraded_to_none(self, mem_db, monkeypatch, tmp_path):
        row = self._run_audit(mem_db, monkeypatch, tmp_path, match=(None, "", ""))
        assert row["recommended_action"] == "none"

    def test_matched_listing_keeps_optimize(self, mem_db, monkeypatch, tmp_path):
        mem_db.execute(
            "INSERT INTO cards (id, name, number, set_id, set_name) VALUES ('sv1-1', 'Sprigatito', '1', 'sv1', 'Scarlet & Violet')"
        )
        row = self._run_audit(mem_db, monkeypatch, tmp_path, match=("sv1-1", "title", ""))
        assert row["recommended_action"] == "optimize"
