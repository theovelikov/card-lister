"""Tests for app.services.ebay_export — title generation with language tags."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models.card import EbayExportSettings
from app.services.ebay_export import (
    _effective_language,
    _finish_from_rarity,
    _language_tag,
    build_aspects,
    build_csv_row,
    cards_without_photos,
    generate_description,
    generate_title,
)
from app.services.title_parsing import extract_finish, extract_language, normalize_language
from tests.conftest import _make_card, _make_listing_item, _make_settings

# ---------------------------------------------------------------------------
# _language_tag
# ---------------------------------------------------------------------------


class TestLanguageTag:
    def test_unknown_language_uppercased(self):
        assert _language_tag("xx") == "XX"


# ---------------------------------------------------------------------------
# _effective_language
# ---------------------------------------------------------------------------


class TestEffectiveLanguage:
    def test_session_ja_overrides_card_en(self):
        assert _effective_language("ja", "en") == "ja"

    def test_session_en_falls_back_to_card_ja(self):
        assert _effective_language("en", "ja") == "ja"

    def test_override_beats_session_and_card(self):
        # A stray German card in a Japanese scan: the user's per-card call wins.
        assert _effective_language("ja", "ja", "de") == "de"

    def test_override_to_english_beats_japanese_card(self):
        # The regression the override exists for: an English card matched against
        # a JA row must be able to go back to English.
        assert _effective_language("ja", "ja", "en") == "en"


# ---------------------------------------------------------------------------
# generate_title — language tag integration
# ---------------------------------------------------------------------------


class TestGenerateTitleLanguage:
    def test_english_card_no_language_tag(self):
        card = _make_card(language="en")
        title = generate_title(card, "Normal", "{name} - {set_name}", language="en")
        assert "[JPN]" not in title
        assert "JPN" not in title

    def test_unspecified_language_falls_back_to_card(self):
        """generate_title's language is authoritative; "" means "use the card's"."""
        card = _make_card(language="ja")
        title = generate_title(card, "Normal", "{name} - {set_name}")
        assert "[JPN]" in title

    def test_explicit_english_override_drops_jpn_tag(self):
        """An explicit override to English wins over a Japanese card row."""
        card = _make_card(language="ja")
        resolved = _effective_language("ja", card.language, "en")
        title = generate_title(card, "Normal", "{name} - {set_name}", language=resolved)
        assert "JPN" not in title

    def test_language_placeholder_no_double_tag(self):
        """When template includes {language} and it resolves to JPN, auto-append should skip."""
        card = _make_card(language="ja")
        title = generate_title(card, "Normal", "{name} {language} - {set_name}", language="ja")
        # JPN should appear exactly once (from placeholder), not twice (placeholder + auto-append)
        assert title.count("JPN") == 1

    def test_title_under_80_chars(self):
        """Language tag should not push title over 80 chars — truncation handles it."""
        card = _make_card(name="A" * 70, language="ja")
        title = generate_title(card, "Normal", "{name} - {set_name}", language="ja")
        assert len(title) <= 80


class TestGenerateTitlePadding:
    def test_short_title_gets_padded(self):
        card = _make_card(types=["Lightning"], hp="60")
        title = generate_title(card, "Normal", "{name} {set_name} TCG")
        assert len(title) > len("Pikachu Base Set TCG")
        assert "Lightning" in title

    def test_padding_respects_80_char_limit(self):
        card = _make_card(name="A" * 50, types=["Fire"], hp="120", subtypes=["Stage 2"])
        title = generate_title(card, "Normal", "{name} TCG")
        assert len(title) <= 80

    def test_padding_skips_duplicates(self):
        card = _make_card(types=["Lightning"], hp="60")
        title = generate_title(card, "Normal", "{name} Lightning TCG")
        assert title.count("Lightning") == 1

    def test_no_candidates_no_padding(self):
        card = _make_card(types=None, hp=None, subtypes=None, artist=None)
        title = generate_title(card, "Normal", "{name} TCG")
        assert title == "Pikachu TCG"


# ---------------------------------------------------------------------------
# _finish_from_rarity — safe holo derivation
# ---------------------------------------------------------------------------


class TestFinishFromRarity:
    def test_rare_holo_derives_holo(self):
        assert _finish_from_rarity("Rare Holo") == "Holo"

    def test_holo_rare_derives_holo(self):
        assert _finish_from_rarity("Holo Rare") == "Holo"

    def test_rare_holo_gx_derives_holo(self):
        assert _finish_from_rarity("Rare Holo GX") == "Holo"

    def test_plain_rare_derives_nothing(self):
        assert _finish_from_rarity("Rare") == ""


# ---------------------------------------------------------------------------
# {year} token + Year Manufactured aspect (SEO)
# ---------------------------------------------------------------------------


class TestYearToken:
    def test_year_renders_from_release_date(self):
        card = _make_card(set_release_date="1999/01/09")
        title = generate_title(card, "Normal", "{name} {set_name} {year} TCG")
        assert "1999" in title

    def test_no_release_date_omits_year(self):
        card = _make_card(set_release_date=None)
        title = generate_title(card, "Normal", "{name} {set_name} {year} TCG")
        assert "  " not in title  # empty token collapsed, no double space

    def test_year_manufactured_aspect(self):
        card = _make_card(set_release_date="1999/01/09")
        aspects = build_aspects(card, "Holo")
        assert aspects.get("Year Manufactured") == ["1999"]

    def test_no_year_aspect_without_date(self):
        card = _make_card(set_release_date=None)
        aspects = build_aspects(card, "Holo")
        assert "Year Manufactured" not in aspects


# ---------------------------------------------------------------------------
# Drop order never sheds a real finish; default template front-loads keywords
# ---------------------------------------------------------------------------


class TestDropOrderProtectsFinish:
    def test_long_title_keeps_reverse_holo(self):
        # Force an over-80-char title; the finish must survive the length trim.
        card = _make_card(
            name="Charizard VSTAR Rainbow",
            set_name="Crown Zenith Galarian Gallery Special",
            rarity="Rare Secret",
            set_release_date="2023/01/20",
        )
        template = EbayExportSettings().title_template
        title = generate_title(card, "Reverse Holo", template, "NM")
        assert len(title) <= 80
        assert extract_finish(title) == "Reverse Holo"

    def test_long_title_keeps_holo(self):
        card = _make_card(
            name="Charizard VSTAR Rainbow",
            set_name="Crown Zenith Galarian Gallery Special",
            rarity="Rare Secret",
            set_release_date="2023/01/20",
        )
        template = EbayExportSettings().title_template
        title = generate_title(card, "Holo", template, "NM")
        assert len(title) <= 80
        assert "holo" in extract_finish(title).lower()


class TestDefaultTemplateFrontLoads:
    def test_name_number_set_in_head(self):
        card = _make_card(name="Charizard", number="4", set_printed_total=102, set_name="Base Set")
        template = EbayExportSettings().title_template
        title = generate_title(card, "Holo", template, "NM")
        head = title[:40]
        assert "Charizard" in head
        assert "4/102" in head
        assert "Base Set" in head

    def test_finish_precedes_rarity(self):
        template = EbayExportSettings().title_template
        assert template.index("{finish}") < template.index("{rarity}")


class TestBrandSuffix:
    def test_no_pokemon_prefix(self):
        card = _make_card(name="Charizard", number="4", set_printed_total=102, set_name="Base Set")
        title = generate_title(card, "Holo", EbayExportSettings().title_template, "NM")
        assert not title.startswith("Pokemon")

    def test_brand_at_end_when_room(self):
        card = _make_card(name="Charizard", number="4", set_printed_total=102, set_name="Base Set")
        title = generate_title(card, "Holo", EbayExportSettings().title_template, "NM")
        assert title.endswith("Pokemon TCG")

    def test_brand_dropped_first_when_tight(self):
        # A long rarity leaves no room for "Pokemon"; it drops but "TCG" stays.
        card = _make_card(
            name="Iono",
            number="80",
            set_printed_total=193,
            set_name="Paldea Evolved",
            rarity="Special Illustration Rare",
            set_release_date="2023/06/09",
        )
        title = generate_title(card, "Reverse Holo", EbayExportSettings().title_template, "NM")
        assert len(title) <= 80
        assert "Pokemon" not in title
        assert title.endswith("TCG")

    def test_padding_keeps_brand_last(self):
        card = _make_card(name="Pikachu", number="4", set_printed_total=102, set_name="Base Set", types=["Lightning"])
        title = generate_title(card, "", EbayExportSettings().title_template, "NM")
        assert title.endswith("Pokemon TCG")


# ---------------------------------------------------------------------------
# build_aspects — Language follows card.language (was hardcoded "English")
# ---------------------------------------------------------------------------


class TestBuildAspectsLanguage:
    def test_english_card(self):
        aspects = build_aspects(_make_card(language="en"), "Normal")
        assert aspects["Language"] == ["English"]

    def test_japanese_card(self):
        aspects = build_aspects(_make_card(language="ja"), "Normal")
        assert aspects["Language"] == ["Japanese"]

    def test_chinese_card(self):
        aspects = build_aspects(_make_card(language="ch"), "Normal")
        assert aspects["Language"] == ["Chinese"]

    def test_unknown_language_defaults_english(self):
        aspects = build_aspects(_make_card(language="xx"), "Normal")
        assert aspects["Language"] == ["English"]

    def test_explicit_language_can_return_to_english(self):
        aspects = build_aspects(_make_card(language="ja"), "Normal", language="en")
        assert aspects["Language"] == ["English"]


# ---------------------------------------------------------------------------
# Title tag and Language aspect must agree — the defect this override exposed:
# a listing titled "[JPN]" used to publish with Language: English.
# ---------------------------------------------------------------------------


class TestTitleAndAspectAgree:
    @pytest.mark.parametrize(
        ("lang", "tag", "aspect"),
        [
            ("ja", "JPN", "Japanese"),
            ("ch", "CHN", "Chinese"),
            ("de", "GER", "German"),
            ("es", "SPA", "Spanish"),
            ("ko", "KOR", "Korean"),
        ],
    )
    def test_tag_matches_aspect(self, lang, tag, aspect):
        card = _make_card(language="en")
        title = generate_title(card, "Normal", "{name} - {set_name}", language=lang)
        aspects = build_aspects(card, "Normal", language=lang)
        assert f"[{tag}]" in title
        assert aspects["Language"] == [aspect]

    @pytest.mark.parametrize("lang", ["ja", "ch", "de", "es", "ko", "fr", "it", "pt", "ru"])
    def test_title_tag_round_trips_through_extract_language(self, lang):
        """A tag we write must parse back to the same code (aspect audit relies on it)."""
        card = _make_card(language="en")
        title = generate_title(card, "Normal", "{name} - {set_name}", language=lang)
        assert normalize_language(extract_language(title)) == lang


# ---------------------------------------------------------------------------
# generate_description — was hardcoded "English" for every Pokemon card
# ---------------------------------------------------------------------------


class TestGenerateDescriptionLanguage:
    def test_uses_explicit_language(self):
        html_out = generate_description(_make_card(language="en"), "Normal", "de")
        assert "German" in html_out

    def test_falls_back_to_card_language(self):
        html_out = generate_description(_make_card(language="ja"), "Normal")
        assert "Japanese" in html_out


class TestCsvPictures:
    def test_catalog_image_fills_picurl_when_the_card_has_no_public_photo(self):
        item = _make_listing_item(image_urls=["local:scans/front.png"])
        row = build_csv_row(item, _make_settings())
        assert row["PicURL"] == "https://images.pokemontcg.io/base1/25_hires.png"
        assert cards_without_photos([item]) == 0

    def test_public_photos_win_over_catalog_art(self):
        item = _make_listing_item(image_urls=["https://i.ebayimg.com/a.jpg", "https://i.ebayimg.com/b.jpg"])
        row = build_csv_row(item, _make_settings())
        assert row["PicURL"] == "https://i.ebayimg.com/a.jpg|https://i.ebayimg.com/b.jpg"

    def test_card_without_any_public_image_is_counted(self):
        item = _make_listing_item(card=_make_card(image_url_large=None, image_url_small="/api/images/x.png"))
        row = build_csv_row(item, _make_settings())
        assert row["PicURL"] == ""
        assert cards_without_photos([item, _make_listing_item()]) == 1

    def test_csv_download_reports_cards_without_photos(self, app_client):
        items = [
            _make_listing_item().model_dump(mode="json"),
            _make_listing_item(card=_make_card(image_url_large=None, image_url_small=None)).model_dump(mode="json"),
        ]
        resp = app_client.post("/api/export/csv", json={"items": items, "settings": _make_settings().model_dump()})
        assert resp.status_code == 200
        assert resp.headers["X-Cards-Without-Photos"] == "1"
        assert "25_hires.png" in resp.text


class TestBrandLedTitle:
    def test_long_title_keeps_leading_brand_and_sheds_condition(self):
        card = _make_card(
            name="Mega Charizard X ex",
            number="125",
            set_name="Phantasmal Flames",
            rarity="Special Illustration Rare",
        )
        template = "{brand} {name} {card_number} {set_name} {rarity} {finish} {condition} TCG"
        title = generate_title(card, "", template, condition="Near Mint", language="en")
        print(title)
        assert len(title) <= 80
        assert title.startswith("Pokemon Mega Charizard X ex")
        assert "Near Mint" not in title
