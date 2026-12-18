"""Tests for app.routers.export and app.services.ebay_export / tcgplayer_export."""

import csv
import io
import json
import sys
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models.card import StorageAssignment
from app.services.ebay_export import (
    CSV_HEADERS as EBAY_CSV_HEADERS,
)
from app.services.ebay_export import (
    build_aspects,
    generate_description,
    generate_title,
    sanitize_ebay_title,
)
from app.services.ebay_export import (
    build_csv_row as ebay_build_csv_row,
)
from app.services.ebay_export import (
    export_csv as ebay_export_csv,
)
from app.services.tcgplayer_export import (
    CSV_HEADERS as TCG_CSV_HEADERS,
)
from app.services.tcgplayer_export import (
    _extract_total as tcp_extract_total,
)
from app.services.tcgplayer_export import (
    _map_condition as tcp_map_condition,
)
from app.services.tcgplayer_export import (
    _normalize_number as tcp_normalize_number,
)
from app.services.tcgplayer_export import (
    _set_name_matches as tcp_set_name_matches,
)
from app.services.tcgplayer_export import (
    _SKUDatabase,
)
from app.services.tcgplayer_export import (
    _totals_compatible as tcp_totals_compatible,
)
from app.services.tcgplayer_export import (
    build_export as tcp_build_export,
)
from app.services.tcgplayer_export import (
    export_csv as tcp_export_csv,
)
from tests.conftest import _make_card, _make_listing_item, _make_settings

# ---------------------------------------------------------------------------
# build_aspects
# ---------------------------------------------------------------------------


class TestBuildAspects:
    def test_multiple_subtypes_collapsed_to_single_value(self):
        """eBay rejects multi-element Card Type arrays (error 25002)."""
        card = _make_card(subtypes=["Stage 2", "ex"])
        aspects = build_aspects(card, "Normal")
        assert aspects["Card Type"] == ["Stage 2 ex"]
        assert len(aspects["Card Type"]) == 1

    def test_no_subtypes_omits_card_type(self):
        card = _make_card(subtypes=None)
        aspects = build_aspects(card, "Normal")
        assert "Card Type" not in aspects

    def test_required_fields_always_present(self):
        card = _make_card()
        aspects = build_aspects(card, "Holo")
        for key in ("Game", "Card Name", "Card Number", "Set", "Language", "Manufacturer", "Finish", "Graded"):
            assert key in aspects, f"Missing required aspect: {key}"
        assert aspects["Game"] == ["Pokémon TCG"]
        assert aspects["Finish"] == ["Holo"]

    def test_optional_fields_omitted_when_none(self):
        card = _make_card(rarity=None, hp=None, artist=None)
        aspects = build_aspects(card, "Normal")
        assert "Rarity" not in aspects
        assert "HP" not in aspects
        assert "Artist" not in aspects

    def test_sku_sets_custom_label(self):
        card = _make_card()
        aspects = build_aspects(card, "Normal", sku="BOX1-5")
        assert aspects["Custom Label"] == ["BOX1-5"]

    def test_multi_value_types_collapsed_to_single_value(self):
        """eBay rejects multi-element Type arrays (error 25002)."""
        card = _make_card(types=["Water", "Fire"])
        aspects = build_aspects(card, "Normal")
        assert aspects["Type"] == ["Water Fire"]


# ---------------------------------------------------------------------------
# sanitize_ebay_title
# ---------------------------------------------------------------------------


class TestSanitizeEbayTitle:
    def test_strips_accented_e(self):
        result = sanitize_ebay_title("Pokémon TCG")
        assert "\u00e9" not in result
        assert "Pokemon" in result

    def test_removes_bundle(self):
        result = sanitize_ebay_title("Card Bundle Deal")
        assert "bundle" not in result.lower()

    def test_removes_lot(self):
        result = sanitize_ebay_title("Pokemon Lot of Cards")
        assert "lot" not in result.lower()

    def test_removes_bulk(self):
        result = sanitize_ebay_title("Bulk Pokemon Cards")
        assert "bulk" not in result.lower()

    def test_plain_text_unchanged(self):
        result = sanitize_ebay_title("Pikachu Base Set 25")
        assert result == "Pikachu Base Set 25"

    def test_collapses_whitespace(self):
        result = sanitize_ebay_title("A   lot   of   spaces")
        # "lot" removed, whitespace collapsed
        assert "  " not in result


# ---------------------------------------------------------------------------
# generate_title
# ---------------------------------------------------------------------------


class TestGenerateTitle:
    def test_truncates_long_title(self):
        card = _make_card(name="Very Long Name Card Pokemon Thunderbolt")
        template = "{name} - {set_name} {rarity} {finish} {condition} Extra Words Here To Fill"
        title = generate_title(card, "Reverse Holo", template, "NM")
        assert len(title) <= 80

    def test_condition_in_template(self):
        card = _make_card()
        title = generate_title(card, "Normal", "{name} ({condition})", "NM")
        assert "(NM)" in title

    def test_set_code_in_template(self):
        card = _make_card(set_ptcgo_code="BS")
        title = generate_title(card, "Normal", "{name} [{set}]")
        assert "[BS]" in title

    def test_specific_finish_preserved_over_rarity(self):
        card = _make_card(rarity="Rare Holo")
        template = "Pokemon {name} {card_number} {set_name} {rarity} {finish} {condition} TCG"
        title = generate_title(card, "Poke Ball Holo", template, "NM")
        assert "Poke Ball Holo" in title
        assert "Rare Holo" not in title
        assert "Rare" in title

    def test_normal_finish_omitted(self):
        card = _make_card(rarity="Uncommon")
        template = "Pokemon {name} {card_number} {set_name} {rarity} {finish} {condition} TCG"
        title = generate_title(card, "Normal", template, "NM")
        assert "Normal" not in title
        assert "Uncommon" in title

    def test_generic_holo_no_duplicate(self):
        card = _make_card(rarity="Rare Holo")
        template = "Pokemon {name} {card_number} {set_name} {rarity} {finish} {condition} TCG"
        title = generate_title(card, "Holo", template, "NM")
        assert title.count("Holo") == 1
        assert "Rare Holo" in title

    def test_reverse_holo_strips_rarity_holo(self):
        card = _make_card(rarity="Rare Holo")
        template = "Pokemon {name} {card_number} {set_name} {rarity} {finish} {condition} TCG"
        title = generate_title(card, "Reverse Holo", template, "NM")
        assert "Reverse Holo" in title
        assert "Rare Holo" not in title

    def test_drop_order_prefers_finish(self):
        card = _make_card(
            name="Sylveon",
            rarity="Rare Holo",
            set_name="Prismatic Evolutions",
            hp="110",
            number="40",
            set_printed_total=131,
        )
        template = "Pokemon {name} {card_number} {set_name} {rarity} {finish} {condition} TCG"
        title = generate_title(card, "Poke Ball Holo", template, "NM")
        assert len(title) <= 80
        assert "Poke Ball Holo" in title


# ---------------------------------------------------------------------------
# generate_description
# ---------------------------------------------------------------------------


class TestGenerateDescription:
    def test_html_escapes_angle_brackets(self):
        card = _make_card(name="Test <script> Card")
        desc = generate_description(card, "Normal")
        assert "<script>" not in desc
        assert "&lt;script&gt;" in desc

    def test_includes_flavor_text_when_present(self):
        card = _make_card(flavor_text="A shocking discovery!")
        desc = generate_description(card, "Normal")
        assert "A shocking discovery!" in desc

    def test_no_flavor_text_section_when_absent(self):
        card = _make_card(flavor_text=None)
        desc = generate_description(card, "Normal")
        assert (
            "italic" not in desc or "font-style" not in desc.split("</table>")[-1].split("<p style")[0]
            if "</table>" in desc
            else True
        )
        # Simpler check: no italic paragraph after table when no flavor text
        assert "font-style: italic" not in desc.split("</table>")[-1].split("Please review")[0]

    def test_includes_card_details(self):
        card = _make_card(rarity="Rare", artist="Ken Sugimori")
        desc = generate_description(card, "Holo")
        assert "Rare" in desc
        assert "Ken Sugimori" in desc
        assert "Holo" in desc


# ---------------------------------------------------------------------------
# ebay build_csv_row
# ---------------------------------------------------------------------------


class TestEbayBuildCsvRow:
    def test_all_csv_headers_present(self):
        item = _make_listing_item(price=5.99)
        settings = _make_settings()
        row = ebay_build_csv_row(item, settings)
        for header in EBAY_CSV_HEADERS:
            assert header in row, f"Missing header: {header}"

    def test_price_fallback_chain(self):
        """When item.price is None, compute_listing_price is called."""
        item = _make_listing_item(price=None)
        settings = _make_settings()
        with patch("app.services.ebay_export.compute_listing_price", return_value=3.50) as mock_price:
            row = ebay_build_csv_row(item, settings)
            mock_price.assert_called_once()
            assert row["StartPrice"] == "3.50"

    def test_explicit_price_used(self):
        item = _make_listing_item(price=9.99)
        settings = _make_settings()
        row = ebay_build_csv_row(item, settings)
        assert row["StartPrice"] == "9.99"

    def test_storage_note_in_description(self):
        storage = StorageAssignment(locationLabel="Box A", position=5)
        item = _make_listing_item(price=1.00, storage=storage)
        settings = _make_settings()
        row = ebay_build_csv_row(item, settings)
        assert "Box A" in row["Description"]
        assert "Slot 5" in row["Description"]

    def test_custom_label_from_storage(self):
        storage = StorageAssignment(locationLabel="Binder1", position=12)
        item = _make_listing_item(price=1.00, storage=storage)
        settings = _make_settings()
        row = ebay_build_csv_row(item, settings)
        assert row["C:Custom Label"] == "Binder1-12"

    def test_returns_option_not_accepted(self):
        item = _make_listing_item(price=1.00)
        settings = _make_settings(returns_accepted=False)
        row = ebay_build_csv_row(item, settings)
        assert row["ReturnsAcceptedOption"] == "ReturnsNotAccepted"


# ---------------------------------------------------------------------------
# TCGPlayer _map_condition
# ---------------------------------------------------------------------------


class TestTCGPlayerMapCondition:
    def test_nm_reverse_holo(self):
        assert tcp_map_condition("NM", "Reverse Holo") == "Near Mint Reverse Holofoil"

    def test_lp_holo(self):
        assert tcp_map_condition("LP", "Holo") == "Lightly Played Holofoil"

    def test_mp_normal(self):
        assert tcp_map_condition("MP", "Normal") == "Moderately Played"

    def test_unknown_condition_defaults_near_mint(self):
        assert tcp_map_condition("UNKNOWN", "Normal") == "Near Mint"


# ---------------------------------------------------------------------------
# TCGPlayer SKU matching & export
# ---------------------------------------------------------------------------


def _make_tcg_export_csv(*rows: dict[str, str]) -> str:
    """Build a fake TCGPlayer pricing export CSV string."""
    headers = [
        "TCGplayer Id",
        "Product Line",
        "Set Name",
        "Product Name",
        "Title",
        "Number",
        "Rarity",
        "Condition",
        "TCG Market Price",
        "TCG Direct Low",
        "TCG Low Price With Shipping",
        "TCG Low Price",
        "Total Quantity",
        "Add to Quantity",
        "TCG Marketplace Price",
        "Photo URL",
    ]
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=headers)
    writer.writeheader()
    for row in rows:
        full = {h: "" for h in headers}
        full.update(row)
        writer.writerow(full)
    return output.getvalue()


class TestNormalizeNumber:
    def test_strips_leading_zeros_and_total(self):
        assert tcp_normalize_number("054/132") == "54"

    def test_alpha_prefix_preserved(self):
        assert tcp_normalize_number("TG01/TG30") == "TG01"


class TestExtractTotal:
    def test_numeric_total(self):
        assert tcp_extract_total("189/165") == 165

    def test_no_total(self):
        assert tcp_extract_total("189") is None

    def test_alpha_total(self):
        assert tcp_extract_total("TG01/TG30") is None


class TestTotalsCompatible:
    def test_card_none(self):
        assert tcp_totals_compatible(None, 165) is True

    def test_catalog_none(self):
        assert tcp_totals_compatible(198, None) is True

    def test_equal(self):
        assert tcp_totals_compatible(198, 198) is True

    def test_different(self):
        assert tcp_totals_compatible(198, 165) is False


class TestSetNameMatches:
    """Tests for _set_name_matches — the function that caused cross-set collisions."""

    # --- Correct matches (should return True) ---

    def test_exact_match(self):
        assert tcp_set_name_matches("Obsidian Flames", "Obsidian Flames") is True

    def test_strip_prefix_code(self):
        assert tcp_set_name_matches("Obsidian Flames", "SV03: Obsidian Flames") is True

    def test_base_set_suffix_sv(self):
        assert tcp_set_name_matches("Scarlet & Violet", "SV01: Scarlet & Violet Base Set") is True

    def test_our_name_has_base_set_suffix(self):
        assert tcp_set_name_matches("Scarlet & Violet Base Set", "SV01: Scarlet & Violet") is True

    # --- Cross-set collisions (must return False) ---

    def test_sv_base_vs_sv_151(self):
        assert tcp_set_name_matches("Scarlet & Violet", "SV: Scarlet & Violet 151") is False

    def test_empty_string_does_not_match(self):
        assert tcp_set_name_matches("", "ME02: Phantasmal Flames") is False

    def test_short_prefix_does_not_match(self):
        assert tcp_set_name_matches("SV", "SV01: Scarlet & Violet Base Set") is False

    def test_obsidian_vs_phantasmal_flames(self):
        assert tcp_set_name_matches("Obsidian Flames", "ME02: Phantasmal Flames") is False

    def test_151_vs_base(self):
        assert tcp_set_name_matches("Scarlet & Violet 151", "SV01: Scarlet & Violet Base Set") is False


class TestTCGPlayerCrossSetCollisions:
    """End-to-end tests for the cross-set SKU matching bug.

    Uses real card data from user sessions to verify that cards from one set
    are NOT matched to SKUs from a different set.
    """

    @staticmethod
    def _build_collision_db():
        """Build a DB with entries from both SV base set and SV 151."""
        db = _SKUDatabase()
        sv1_rows = [
            {
                "TCGplayer Id": "7100189",
                "Product Line": "Pokemon",
                "Set Name": "SV01: Scarlet & Violet Base Set",
                "Product Name": "Professor's Research - 189/198",
                "Number": "189/198",
                "Rarity": "Uncommon",
                "Condition": "Near Mint Holofoil",
                "Total Quantity": "0",
                "Add to Quantity": "0",
                "TCG Marketplace Price": "",
                "Title": "",
                "TCG Market Price": "",
                "TCG Direct Low": "",
                "TCG Low Price With Shipping": "",
                "TCG Low Price": "",
                "Photo URL": "",
                "_catalog_total": 198,
            },
            {
                "TCGplayer Id": "7100190",
                "Product Line": "Pokemon",
                "Set Name": "SV01: Scarlet & Violet Base Set",
                "Product Name": "Professor's Research - 190/198",
                "Number": "190/198",
                "Rarity": "Uncommon",
                "Condition": "Near Mint Holofoil",
                "Total Quantity": "0",
                "Add to Quantity": "0",
                "TCG Marketplace Price": "",
                "Title": "",
                "TCG Market Price": "",
                "TCG Direct Low": "",
                "TCG Low Price With Shipping": "",
                "TCG Low Price": "",
                "Photo URL": "",
                "_catalog_total": 198,
            },
            {
                "TCGplayer Id": "7100166",
                "Product Line": "Pokemon",
                "Set Name": "SV01: Scarlet & Violet Base Set",
                "Product Name": "Arven - 166/198",
                "Number": "166/198",
                "Rarity": "Uncommon",
                "Condition": "Near Mint Holofoil",
                "Total Quantity": "0",
                "Add to Quantity": "0",
                "TCG Marketplace Price": "",
                "Title": "",
                "TCG Market Price": "",
                "TCG Direct Low": "",
                "TCG Low Price With Shipping": "",
                "TCG Low Price": "",
                "Photo URL": "",
                "_catalog_total": 198,
            },
        ]
        sv151_rows = [
            {
                "TCGplayer Id": "7436617",
                "Product Line": "Pokemon",
                "Set Name": "SV: Scarlet & Violet 151",
                "Product Name": "Golem ex - 189/165",
                "Number": "189/165",
                "Rarity": "Ultra Rare",
                "Condition": "Near Mint Holofoil",
                "Total Quantity": "0",
                "Add to Quantity": "0",
                "TCG Marketplace Price": "",
                "Title": "",
                "TCG Market Price": "",
                "TCG Direct Low": "",
                "TCG Low Price With Shipping": "",
                "TCG Low Price": "",
                "Photo URL": "",
                "_catalog_total": 165,
            },
            {
                "TCGplayer Id": "7436632",
                "Product Line": "Pokemon",
                "Set Name": "SV: Scarlet & Violet 151",
                "Product Name": "Kangaskhan ex - 190/165",
                "Number": "190/165",
                "Rarity": "Ultra Rare",
                "Condition": "Near Mint Holofoil",
                "Total Quantity": "0",
                "Add to Quantity": "0",
                "TCG Marketplace Price": "",
                "Title": "",
                "TCG Market Price": "",
                "TCG Direct Low": "",
                "TCG Low Price With Shipping": "",
                "TCG Low Price": "",
                "Photo URL": "",
                "_catalog_total": 165,
            },
            {
                "TCGplayer Id": "7436500",
                "Product Line": "Pokemon",
                "Set Name": "SV: Scarlet & Violet 151",
                "Product Name": "Bulbasaur - 166/165",
                "Number": "166/165",
                "Rarity": "Illustration Rare",
                "Condition": "Near Mint Holofoil",
                "Total Quantity": "0",
                "Add to Quantity": "0",
                "TCG Marketplace Price": "",
                "Title": "",
                "TCG Market Price": "",
                "TCG Direct Low": "",
                "TCG Low Price With Shipping": "",
                "TCG Low Price": "",
                "Photo URL": "",
                "_catalog_total": 165,
            },
        ]
        # Add SV 151 rows first so they appear before SV1 in by_num
        # (simulates the real catalog ordering that caused the bug)
        for row in sv151_rows + sv1_rows:
            norm = tcp_normalize_number(row["Number"])
            db.add(row, norm)
        return db

    def _export(self, items, settings, db=None):
        if db is None:
            db = self._build_collision_db()
        with patch("app.services.tcgplayer_export._get_sku_db", return_value=db):
            return tcp_export_csv(items, settings)

    def test_professors_research_189_matches_sv1_not_golem_ex(self):
        """Professor's Research #189 from SV base set must NOT match Golem ex from SV 151."""
        card = _make_card(
            name="Professor's Research (Professor Sada)",
            number="189",
            set_name="Scarlet & Violet",
            set_id="sv1",
            set_printed_total=198,
        )
        item = _make_listing_item(card=card, finish="Holo", price=0.99, quantity=1)
        csv_str = self._export([item], _make_settings())
        reader = csv.DictReader(io.StringIO(csv_str))
        rows = list(reader)
        assert len(rows) == 1
        assert rows[0]["TCGplayer Id"] == "7100189"
        assert "Golem" not in rows[0]["Product Name"]
        assert rows[0]["Set Name"] == "SV01: Scarlet & Violet Base Set"

    def test_mega_evolution_vs_promo(self):
        """Clawitzer #38 from Mega Evolution must NOT match ME: Mega Evolution Promo."""
        db = _SKUDatabase()
        promo_row = {
            "TCGplayer Id": "9900038",
            "Product Line": "Pokemon",
            "Set Name": "ME: Mega Evolution Promo",
            "Product Name": "Charmander - 038",
            "Number": "038",
            "Rarity": "Promo",
            "Condition": "Near Mint Holofoil",
            "Total Quantity": "0",
            "Add to Quantity": "0",
            "TCG Marketplace Price": "",
            "Title": "",
            "TCG Market Price": "",
            "TCG Direct Low": "",
            "TCG Low Price With Shipping": "",
            "TCG Low Price": "",
            "Photo URL": "",
            "_catalog_total": None,
        }
        me1_row = {
            "TCGplayer Id": "8937038",
            "Product Line": "Pokemon",
            "Set Name": "ME01: Mega Evolution",
            "Product Name": "Clawitzer - 038/132",
            "Number": "038/132",
            "Rarity": "Rare",
            "Condition": "Near Mint Holofoil",
            "Total Quantity": "0",
            "Add to Quantity": "0",
            "TCG Marketplace Price": "",
            "Title": "",
            "TCG Market Price": "",
            "TCG Direct Low": "",
            "TCG Low Price With Shipping": "",
            "TCG Low Price": "",
            "Photo URL": "",
            "_catalog_total": 132,
        }
        db.add(promo_row, "38")
        db.add(me1_row, "38")

        card = _make_card(
            name="Clawitzer",
            number="38",
            set_name="Mega Evolution",
            set_id="me1",
            set_printed_total=132,
        )
        item = _make_listing_item(card=card, finish="Holo", price=0.99, quantity=1)
        csv_str = self._export([item], _make_settings(), db=db)
        reader = csv.DictReader(io.StringIO(csv_str))
        rows = list(reader)
        assert len(rows) == 1
        assert rows[0]["TCGplayer Id"] == "8937038"
        assert "Charmander" not in rows[0]["Product Name"]

    def test_phantasmal_flames_correct_match(self):
        """Flygon #53 from Phantasmal Flames should match ME02 correctly."""
        db = _SKUDatabase()
        me2_row = {
            "TCGplayer Id": "8996084",
            "Product Line": "Pokemon",
            "Set Name": "ME02: Phantasmal Flames",
            "Product Name": "Flygon - 053/094",
            "Number": "053/094",
            "Rarity": "Rare",
            "Condition": "Near Mint Holofoil",
            "Total Quantity": "0",
            "Add to Quantity": "0",
            "TCG Marketplace Price": "",
            "Title": "",
            "TCG Market Price": "",
            "TCG Direct Low": "",
            "TCG Low Price With Shipping": "",
            "TCG Low Price": "",
            "Photo URL": "",
            "_catalog_total": 94,
        }
        other_row = {
            "TCGplayer Id": "5000053",
            "Product Line": "Pokemon",
            "Set Name": "SV01: Scarlet & Violet Base Set",
            "Product Name": "Smoliv - 053/198",
            "Number": "053/198",
            "Rarity": "Common",
            "Condition": "Near Mint Holofoil",
            "Total Quantity": "0",
            "Add to Quantity": "0",
            "TCG Marketplace Price": "",
            "Title": "",
            "TCG Market Price": "",
            "TCG Direct Low": "",
            "TCG Low Price With Shipping": "",
            "TCG Low Price": "",
            "Photo URL": "",
            "_catalog_total": 198,
        }
        db.add(other_row, "53")
        db.add(me2_row, "53")

        card = _make_card(
            name="Flygon",
            number="53",
            set_name="Phantasmal Flames",
            set_id="me2",
            set_printed_total=94,
        )
        item = _make_listing_item(card=card, finish="Holo", price=0.99, quantity=1)
        csv_str = self._export([item], _make_settings(), db=db)
        reader = csv.DictReader(io.StringIO(csv_str))
        rows = list(reader)
        assert len(rows) == 1
        assert rows[0]["TCGplayer Id"] == "8996084"
        assert rows[0]["Set Name"] == "ME02: Phantasmal Flames"

    def test_total_filter_blocks_wrong_set(self):
        """Card with set_printed_total=198 must NOT match catalog entry with /165 total."""
        card = _make_card(
            name="Switch",
            number="194",
            set_name="Scarlet & Violet",
            set_id="sv1",
            set_printed_total=198,
        )
        db = _SKUDatabase()
        wrong_row = {
            "TCGplayer Id": "7436700",
            "Product Line": "Pokemon",
            "Set Name": "SV: Scarlet & Violet 151",
            "Product Name": "Bill's Transfer - 194/165",
            "Number": "194/165",
            "Rarity": "Illustration Rare",
            "Condition": "Near Mint Holofoil",
            "Total Quantity": "0",
            "Add to Quantity": "0",
            "TCG Marketplace Price": "",
            "Title": "",
            "TCG Market Price": "",
            "TCG Direct Low": "",
            "TCG Low Price With Shipping": "",
            "TCG Low Price": "",
            "Photo URL": "",
            "_catalog_total": 165,
        }
        db.add(wrong_row, "194")

        item = _make_listing_item(card=card, finish="Holo", price=0.99, quantity=1)
        csv_str = self._export([item], _make_settings(), db=db)
        reader = csv.DictReader(io.StringIO(csv_str))
        rows = list(reader)
        assert len(rows) == 0

    def test_none_set_printed_total_still_matches(self):
        """Cards without set_printed_total should still match (graceful degradation)."""
        card = _make_card(
            name="Thundurus",
            number="33",
            set_name="Black Bolt",
            set_id="sv6a",
            set_printed_total=None,
        )
        db = _SKUDatabase()
        row = {
            "TCGplayer Id": "8815327",
            "Product Line": "Pokemon",
            "Set Name": "SV: Black Bolt",
            "Product Name": "Thundurus",
            "Number": "033/064",
            "Rarity": "Rare",
            "Condition": "Near Mint Holofoil",
            "Total Quantity": "0",
            "Add to Quantity": "0",
            "TCG Marketplace Price": "",
            "Title": "",
            "TCG Market Price": "",
            "TCG Direct Low": "",
            "TCG Low Price With Shipping": "",
            "TCG Low Price": "",
            "Photo URL": "",
            "_catalog_total": 64,
        }
        db.add(row, "33")

        item = _make_listing_item(card=card, finish="Holo", price=0.99, quantity=1)
        csv_str = self._export([item], _make_settings(), db=db)
        reader = csv.DictReader(io.StringIO(csv_str))
        rows = list(reader)
        assert len(rows) == 1
        assert rows[0]["TCGplayer Id"] == "8815327"

    def test_multiple_sessions_dont_cross_contaminate(self):
        """Bulk export of cards from different sets must not merge into wrong SKUs."""
        db = self._build_collision_db()
        sv1_card = _make_card(
            name="Professor's Research",
            number="189",
            set_name="Scarlet & Violet",
            set_id="sv1",
            set_printed_total=198,
        )
        sv151_card = _make_card(
            name="Golem ex",
            number="189",
            set_name="Scarlet & Violet 151",
            set_id="sv3pt5",
            set_printed_total=165,
        )
        items = [
            _make_listing_item(card=sv1_card, finish="Holo", price=0.50, quantity=1),
            _make_listing_item(card=sv151_card, finish="Holo", price=8.00, quantity=1),
        ]
        csv_str = self._export(items, _make_settings(), db=db)
        reader = csv.DictReader(io.StringIO(csv_str))
        rows = list(reader)
        assert len(rows) == 2
        skus = {r["TCGplayer Id"] for r in rows}
        assert "7100189" in skus
        assert "7436617" in skus


class TestTCGPlayerExportWithSKU:
    """Tests for export_csv with bundled SKU lookup."""

    @staticmethod
    def _build_mock_db():
        db = _SKUDatabase()
        rows = [
            {
                "TCGplayer Id": "8001001",
                "Product Line": "Pokemon",
                "Set Name": "BS01: Base Set",
                "Product Name": "Pikachu",
                "Number": "025/102",
                "Rarity": "Common",
                "Condition": "Near Mint",
                "Total Quantity": "0",
                "Add to Quantity": "0",
                "TCG Marketplace Price": "",
                "Title": "",
                "TCG Market Price": "",
                "TCG Direct Low": "",
                "TCG Low Price With Shipping": "",
                "TCG Low Price": "",
                "Photo URL": "",
                "_catalog_total": 102,
            },
            {
                "TCGplayer Id": "8001002",
                "Product Line": "Pokemon",
                "Set Name": "BS01: Base Set",
                "Product Name": "Pikachu",
                "Number": "025/102",
                "Rarity": "Common",
                "Condition": "Lightly Played",
                "Total Quantity": "0",
                "Add to Quantity": "0",
                "TCG Marketplace Price": "",
                "Title": "",
                "TCG Market Price": "",
                "TCG Direct Low": "",
                "TCG Low Price With Shipping": "",
                "TCG Low Price": "",
                "Photo URL": "",
                "_catalog_total": 102,
            },
            {
                "TCGplayer Id": "8001003",
                "Product Line": "Pokemon",
                "Set Name": "BS01: Base Set",
                "Product Name": "Pikachu",
                "Number": "025/102",
                "Rarity": "Common",
                "Condition": "Near Mint Holofoil",
                "Total Quantity": "0",
                "Add to Quantity": "0",
                "TCG Marketplace Price": "",
                "Title": "",
                "TCG Market Price": "",
                "TCG Direct Low": "",
                "TCG Low Price With Shipping": "",
                "TCG Low Price": "",
                "Photo URL": "",
                "_catalog_total": 102,
            },
        ]
        for row in rows:
            db.add(row, "25")
        return db

    def _export(self, items, settings):
        with patch("app.services.tcgplayer_export._get_sku_db", return_value=self._build_mock_db()):
            return tcp_export_csv(items, settings)

    def test_matched_row_uses_tcgplayer_sku(self):
        # set_name="Base Set" should fuzzy-match "BS01: Base Set"
        card = _make_card()
        item = _make_listing_item(card=card, price=5.00, quantity=3)
        settings = _make_settings()
        csv_str = self._export([item], settings)
        reader = csv.DictReader(io.StringIO(csv_str))
        rows = list(reader)
        assert len(rows) == 1
        assert rows[0]["TCGplayer Id"] == "8001001"
        assert rows[0]["Add to Quantity"] == "3"
        assert rows[0]["Set Name"] == "BS01: Base Set"
        assert rows[0]["Number"] == "025/102"

    def test_matched_holofoil_uses_correct_sku(self):
        card = _make_card()
        item = _make_listing_item(card=card, finish="Holo", price=8.00, quantity=1)
        settings = _make_settings()
        csv_str = self._export([item], settings)
        reader = csv.DictReader(io.StringIO(csv_str))
        rows = list(reader)
        assert len(rows) == 1
        assert rows[0]["TCGplayer Id"] == "8001003"

    def test_duplicate_skus_are_combined(self):
        card = _make_card()
        items = [
            _make_listing_item(card=card, price=5.00, quantity=2),
            _make_listing_item(card=card, price=5.00, quantity=3),
        ]
        settings = _make_settings()
        csv_str = self._export(items, settings)
        reader = csv.DictReader(io.StringIO(csv_str))
        rows = list(reader)
        assert len(rows) == 1
        assert rows[0]["Add to Quantity"] == "5"

    def test_unmatched_item_excluded(self):
        """Unmatched items (no SKU) are excluded — TCGPlayer rejects null IDs."""
        card = _make_card(name="Charizard", number="4", set_name="Unknown Set")
        item = _make_listing_item(card=card, price=99.00, quantity=1)
        settings = _make_settings()
        csv_str = self._export([item], settings)
        reader = csv.DictReader(io.StringIO(csv_str))
        rows = list(reader)
        assert len(rows) == 0

    def test_condition_variant_fallback_to_holofoil(self):
        """When a card has finish=Normal but the catalog only has Holofoil,
        the condition-variant fallback should find the Holofoil SKU."""
        db = _SKUDatabase()
        row = {
            "TCGplayer Id": "7426391",
            "Product Line": "Pokemon",
            "Set Name": "Trick or Trade BOOster Bundle 2023",
            "Product Name": "Houndoom",
            "Number": "034/198",
            "Rarity": "Common",
            "Condition": "Near Mint Holofoil",
            "Total Quantity": "0",
            "Add to Quantity": "0",
            "TCG Marketplace Price": "",
            "Title": "",
            "TCG Market Price": "",
            "TCG Direct Low": "",
            "TCG Low Price With Shipping": "",
            "TCG Low Price": "",
            "Photo URL": "",
            "_catalog_total": 198,
        }
        db.add(row, "34")
        card = _make_card(
            name="Houndoom",
            number="34",
            set_name="Trick or Trade BOOster Bundle 2023",
        )
        item = _make_listing_item(card=card, finish="Normal", price=0.99, quantity=1)
        settings = _make_settings()
        with patch("app.services.tcgplayer_export._get_sku_db", return_value=db):
            csv_str = tcp_export_csv([item], settings)
        reader = csv.DictReader(io.StringIO(csv_str))
        rows = list(reader)
        assert len(rows) == 1
        assert rows[0]["TCGplayer Id"] == "7426391"
        assert rows[0]["Condition"] == "Near Mint Holofoil"


# ---------------------------------------------------------------------------
# export_csv (eBay)
# ---------------------------------------------------------------------------


class TestExportCsv:
    def test_multiple_items(self):
        items = [_make_listing_item(price=float(i)) for i in range(1, 4)]
        settings = _make_settings()
        csv_str = ebay_export_csv(items, settings)
        reader = csv.DictReader(io.StringIO(csv_str))
        rows = list(reader)
        assert len(rows) == 3


# ---------------------------------------------------------------------------
# Router tests
# ---------------------------------------------------------------------------


class TestExportRouter:
    def test_csv_empty_items_returns_400(self, app_client):
        resp = app_client.post(
            "/api/export/csv",
            json={"items": [], "settings": _make_settings().model_dump()},
        )
        assert resp.status_code == 400

    def test_csv_with_items_returns_streaming(self, app_client):
        item = _make_listing_item(price=5.99)
        body = {
            "items": [item.model_dump()],
            "settings": _make_settings().model_dump(),
        }
        resp = app_client.post("/api/export/csv", json=body)
        assert resp.status_code == 200
        assert "text/csv" in resp.headers.get("content-type", "")

    def test_csv_preview_returns_structure(self, app_client):
        item = _make_listing_item(price=5.99)
        body = {
            "items": [item.model_dump()],
            "settings": _make_settings().model_dump(),
        }
        resp = app_client.post("/api/export/csv/preview", json=body)
        assert resp.status_code == 200
        data = resp.json()
        assert "total_items" in data
        assert "headers" in data
        assert "preview_rows" in data
        assert "full_csv" in data
        assert data["total_items"] == 1

    def test_csv_preview_empty_returns_400(self, app_client):
        resp = app_client.post(
            "/api/export/csv/preview",
            json={"items": [], "settings": _make_settings().model_dump()},
        )
        assert resp.status_code == 400

    def test_tcgplayer_csv_returns_200(self, app_client):
        item = _make_listing_item(price=3.00)
        body = {
            "items": [item.model_dump()],
            "settings": _make_settings().model_dump(),
        }
        resp = app_client.post("/api/export/tcgplayer/csv", json=body)
        assert resp.status_code == 200
        assert "text/csv" in resp.headers.get("content-type", "")

    def test_tcgplayer_csv_empty_returns_400(self, app_client):
        resp = app_client.post(
            "/api/export/tcgplayer/csv",
            json={"items": [], "settings": _make_settings().model_dump()},
        )
        assert resp.status_code == 400

    def test_tcgplayer_preview_returns_structure(self, app_client):
        item = _make_listing_item(price=3.00)
        body = {
            "items": [item.model_dump()],
            "settings": _make_settings().model_dump(),
        }
        resp = app_client.post("/api/export/tcgplayer/csv/preview", json=body)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_items"] == 1

    def test_ebay_api_status(self, app_client, mock_ebay_connected):
        resp = app_client.get("/api/export/ebay-api/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data["can_publish"] is True
        assert "sandbox" in data

    def test_ebay_api_status_disconnected(self, app_client):
        with patch(
            "app.routers.export.get_auth_status",
            return_value={
                "connected": False,
                "sandbox": True,
            },
        ):
            resp = app_client.get("/api/export/ebay-api/status")
        assert resp.status_code == 200
        assert resp.json()["can_publish"] is False


def _promo_sku_db() -> _SKUDatabase:
    db = _SKUDatabase()
    row = {h: "" for h in TCG_CSV_HEADERS}
    row.update(
        {
            "TCGplayer Id": "5486145",
            "Product Line": "Pokemon",
            "Set Name": "SWSH: Sword & Shield Promo Cards",
            "Product Name": "Lucario V - SWSH213",
            "Number": "SWSH213",
            "Rarity": "Promo",
            "Condition": "Near Mint Holofoil",
            "_catalog_total": None,
        }
    )
    db.add(row, "SWSH213")
    return db


def _lucario_promo():
    return _make_card(
        id="swshp-SWSH213",
        name="Lucario V",
        number="SWSH213",
        set_id="swshp",
        set_name="SWSH Black Star Promos",
        set_printed_total=307,
    )


class TestTCGPlayerSkippedCards:
    def test_black_star_promo_matches_tcgplayer_promo_set(self):
        item = _make_listing_item(card=_lucario_promo(), finish="Holo", price=4.0)
        with patch("app.services.tcgplayer_export._get_sku_db", return_value=_promo_sku_db()):
            export = tcp_build_export([item], _make_settings())
        rows = list(csv.DictReader(io.StringIO(export.csv)))
        assert [r["TCGplayer Id"] for r in rows] == ["5486145"]
        assert export.exported == [item]
        assert export.skipped == []

    def test_unmatched_and_magic_cards_are_reported(self):
        unknown = _make_listing_item(card=_make_card(name="Ghost", number="999", set_name="Nowhere"))
        magic = _make_listing_item(card=_make_card(name="Cloudseeder", number="57", set_id="tsr", game="mtg"))
        with patch("app.services.tcgplayer_export._get_sku_db", return_value=_promo_sku_db()):
            export = tcp_build_export([unknown, magic], _make_settings())
        assert export.exported == []
        assert [(s.name, s.reason) for s in export.skipped] == [
            ("Ghost", "no TCGplayer product matches this set, number and finish"),
            ("Cloudseeder", "TCGplayer export covers Pokemon cards only"),
        ]

    def test_router_reports_skipped_and_records_only_exported(self, app_client):
        lucario = _make_listing_item(card=_lucario_promo(), finish="Holo", price=4.0)
        ghost = _make_listing_item(card=_make_card(name="Ghost", number="999", set_name="Nowhere"), price=1.0)
        body = {
            "items": [lucario.model_dump(), ghost.model_dump()],
            "settings": _make_settings().model_dump(),
            "record_inventory": True,
            "session_id": "s1",
        }
        with (
            patch("app.services.tcgplayer_export._get_sku_db", return_value=_promo_sku_db()),
            patch("app.services.tcgplayer_inventory.record_export") as record,
            patch("app.routers.export._save_latest_tcgplayer_csv"),
        ):
            resp = app_client.post("/api/export/tcgplayer/csv", json=body)
        assert resp.status_code == 200
        assert "5486145" in resp.text
        skipped = json.loads(unquote(resp.headers["x-tcgplayer-skipped"]))
        assert [s["name"] for s in skipped] == ["Ghost"]
        recorded_items = record.call_args.kwargs["items"]
        assert [i.card.name for i in recorded_items] == ["Lucario V"]

    def test_router_caps_skipped_details_but_lists_every_index(self, app_client):
        lucario = _make_listing_item(card=_lucario_promo(), finish="Holo", price=4.0)
        ghosts = [
            _make_listing_item(card=_make_card(name=f"Ghost {n}", number="999", set_name="Nowhere"), price=1.0)
            for n in range(200)
        ]
        body = {
            "items": [lucario.model_dump(), *(g.model_dump() for g in ghosts)],
            "settings": _make_settings().model_dump(),
        }
        with (
            patch("app.services.tcgplayer_export._get_sku_db", return_value=_promo_sku_db()),
            patch("app.routers.export._save_latest_tcgplayer_csv"),
        ):
            resp = app_client.post("/api/export/tcgplayer/csv", json=body)
        assert resp.status_code == 200
        assert len(resp.headers["x-tcgplayer-skipped"]) < 8192
        assert len(json.loads(unquote(resp.headers["x-tcgplayer-skipped"]))) == 25
        assert resp.headers["x-tcgplayer-skipped-count"] == "200"
        assert resp.headers["x-tcgplayer-skipped-indexes"].split(",") == [str(i) for i in range(1, 201)]

    def test_router_rejects_export_with_no_matches(self, app_client):
        ghost = _make_listing_item(card=_make_card(name="Ghost", number="999", set_name="Nowhere"), price=1.0)
        body = {
            "items": [ghost.model_dump()],
            "settings": _make_settings().model_dump(),
            "record_inventory": True,
            "session_id": "s1",
        }
        with (
            patch("app.services.tcgplayer_export._get_sku_db", return_value=_promo_sku_db()),
            patch("app.services.tcgplayer_inventory.record_export") as record,
            patch("app.routers.export._save_latest_tcgplayer_csv") as save,
        ):
            resp = app_client.post("/api/export/tcgplayer/csv", json=body)
        assert resp.status_code == 422
        assert [s["name"] for s in resp.json()["detail"]["skipped"]] == ["Ghost"]
        record.assert_not_called()
        save.assert_not_called()
