"""Tests for app.services.ebay_listing_dedup — title deduplication and variation."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.ebay_listing_dedup import (
    _card_key,
    _fit_suffix,
    _get_suffix_candidates,
    _normalize_title,
    _title_exists,
    card_key_from_card,
    generate_varied_title,
)
from tests.conftest import _make_card

# ---------------------------------------------------------------------------
# _card_key
# ---------------------------------------------------------------------------


class TestCardKey:
    def test_strips_whitespace(self):
        assert _card_key("  Pikachu  ", " Base Set ", " 25 ") == "pikachu|base set|25"

    def test_card_key_from_card(self):
        card = _make_card(name="Charizard", set_name="Base Set", number="4")
        key = card_key_from_card(card)
        assert key == "charizard|base set|4"


# ---------------------------------------------------------------------------
# _get_suffix_candidates
# ---------------------------------------------------------------------------


class TestGetSuffixCandidates:
    def test_card_with_all_attributes(self):
        card = _make_card(
            types=["Fire"],
            hp="120",
            subtypes=["Stage 2"],
            artist="Mitsuhiro Arita",
            national_pokedex_numbers=[6],
        )
        candidates = _get_suffix_candidates(card)
        assert "Fire" in candidates
        assert "Stage 2" in candidates
        assert "Arita" in candidates  # last name only
        assert "#6" in candidates

    def test_card_missing_optional_attrs(self):
        card = _make_card(types=None, hp=None, subtypes=None, artist=None)
        candidates = _get_suffix_candidates(card)
        assert candidates == []

    def test_artist_last_name_extraction(self):
        card = _make_card(
            types=None,
            hp=None,
            subtypes=None,
            artist="Ken Sugimori",
        )
        candidates = _get_suffix_candidates(card)
        assert candidates == ["Sugimori"]

    def test_artist_single_name(self):
        card = _make_card(
            types=None,
            hp=None,
            subtypes=None,
            artist="TOKIYA",
        )
        candidates = _get_suffix_candidates(card)
        assert candidates == ["TOKIYA"]

    def test_uses_first_type_only(self):
        card = _make_card(types=["Water", "Fire"], hp=None, subtypes=None, artist=None)
        candidates = _get_suffix_candidates(card)
        assert candidates == ["Water"]


# ---------------------------------------------------------------------------
# _normalize_title
# ---------------------------------------------------------------------------


class TestNormalizeTitle:
    def test_strips_special_chars(self):
        assert _normalize_title("Pikachu - Base Set (NM)") == "pikachubasesetnm"

    def test_preserves_digits(self):
        assert _normalize_title("Card #25/102") == "card25102"


# ---------------------------------------------------------------------------
# _title_exists
# ---------------------------------------------------------------------------


class TestTitleExists:
    def test_case_insensitive_match(self):
        assert _title_exists("pikachu base set", ["PIKACHU BASE SET"])

    def test_no_match(self):
        assert not _title_exists("Pikachu", ["Charizard", "Blastoise"])

    def test_ignores_special_chars_in_comparison(self):
        assert _title_exists("Pikachu - Base Set", ["Pikachu Base Set"])


# ---------------------------------------------------------------------------
# _fit_suffix
# ---------------------------------------------------------------------------


class TestFitSuffix:
    def test_suffix_fits_within_limit(self):
        result = _fit_suffix("Short Title", "Fire", max_len=80)
        assert result == "Short Title Fire"

    def test_suffix_requires_base_truncation(self):
        base = "A" * 75
        result = _fit_suffix(base, "Suffix", max_len=80)
        assert len(result) <= 80
        assert result.endswith("Suffix")

    def test_suffix_alone_exceeds_max(self):
        # Suffix too long relative to title (available < 20)
        result = _fit_suffix("Base", "X" * 70, max_len=80)
        assert len(result) <= 80

    def test_exact_fit(self):
        base = "A" * 70
        suffix = "B" * 9  # 70 + 1 (space) + 9 = 80
        result = _fit_suffix(base, suffix, max_len=80)
        assert len(result) == 80

    def test_truncation_avoids_mid_word_cut(self):
        base = "Pokemon Card Pikachu Base Set"
        suffix = "X" * 60
        result = _fit_suffix(base, suffix, max_len=80)
        # Should truncate at a word boundary, not mid-word
        text_before_suffix = result[: result.rfind(" " + "X")]
        assert not text_before_suffix.endswith("Bas")  # shouldn't cut "Base" mid-word


# ---------------------------------------------------------------------------
# generate_varied_title
# ---------------------------------------------------------------------------


class TestGenerateVariedTitle:
    def test_no_existing_titles_returns_base(self):
        card = _make_card()
        title = generate_varied_title(card, "Normal", "{name} - {set_name}", "NM", None)
        assert "Pikachu" in title
        assert "Base Set" in title

    def test_base_not_in_existing_returns_base(self):
        card = _make_card()
        existing = {"other|card|1": ["Other Card Title"]}
        title = generate_varied_title(card, "Normal", "{name} - {set_name}", "NM", existing)
        assert "Pikachu" in title

    def test_duplicate_gets_suffix(self):
        card = _make_card(types=["Lightning"], hp="60", subtypes=["Basic"])
        base_title = "Pikachu - Base Set (NM) Normal"
        key = card_key_from_card(card)
        existing = {key: [base_title]}
        title = generate_varied_title(
            card,
            "Normal",
            "{name} - {set_name} ({condition}) {finish}",
            "NM",
            existing,
        )
        # Should differ from the base title
        assert _normalize_title(title) != _normalize_title(base_title)

    def test_all_combos_exhausted_uses_numeric_fallback(self):
        card = _make_card(types=None, hp=None, subtypes=None, artist=None)
        from app.services.ebay_export import generate_title

        tmpl = "{name} - {set_name} ({condition}) {finish}"
        base_title = generate_title(card, "Normal", tmpl, "NM")
        key = card_key_from_card(card)
        existing = {key: [base_title]}
        title = generate_varied_title(card, "Normal", tmpl, "NM", existing)
        assert "(2)" in title

    def test_numeric_fallback_increments(self):
        card = _make_card(types=None, hp=None, subtypes=None, artist=None)
        from app.services.ebay_export import generate_title, sanitize_ebay_title

        tmpl = "{name} - {set_name} ({condition}) {finish}"
        base_title = generate_title(card, "Normal", tmpl, "NM")
        key = card_key_from_card(card)
        title_with_2 = sanitize_ebay_title(_fit_suffix(base_title, "(2)"))
        existing = {key: [base_title, title_with_2]}
        title = generate_varied_title(card, "Normal", tmpl, "NM", existing)
        assert "(3)" in title

    def test_candidates_already_in_base_title_are_skipped(self):
        card = _make_card(types=["Lightning"], hp=None, subtypes=None, artist=None)
        from app.services.ebay_export import generate_title

        tmpl = "{name} Lightning - {set_name} ({condition}) {finish}"
        base_title = generate_title(card, "Normal", tmpl, "NM")
        assert "Lightning" in base_title
        key = card_key_from_card(card)
        existing = {key: [base_title]}
        title = generate_varied_title(card, "Normal", tmpl, "NM", existing)
        assert "(2)" in title
