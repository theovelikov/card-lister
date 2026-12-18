"""Tests for sold-listing resilience in the combine-duplicates flow.

Covers:
- build_combinable_groups excludes item_ids that have a recent sale (reconcile).
- combine_listings_flow keeps sold listings out of the eBay calls but still
  reassigns them locally, promotes a live primary, and excludes phantom qty.
- _is_already_ended_error recognises eBay "already ended" EndItem failures.
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import inventory_service
from app.services.ebay_trading_api import _is_already_ended_error


@pytest.fixture(autouse=True)
def isolated_inventory(inventory_db_path):
    """Detection reads only the test inventory database."""


def _item(item_id: str, qty: int = 1, **extra) -> dict:
    base = {
        "item_id": item_id,
        "sku": f"SKU-{item_id}",
        "title": f"Card {item_id}",
        "quantity": qty,
        "price": qty,
        "aspects": {},
        "image_url": "",
    }
    base.update(extra)
    return base


# ---------------------------------------------------------------------------
# build_combinable_groups — precedence claiming across fuzzy tiers
# ---------------------------------------------------------------------------


class TestBuildCombinableGroupsPrecedence:
    def test_high_confidence_group_claims_items_from_weaker_group(self):
        cached = {"items": [_item("A"), _item("B"), _item("C")]}
        fuzzy_raw = [
            {
                "match_type": "title_fuzzy",
                "confidence": "medium",
                "count": 2,
                "titles": ["Card A", "Card B"],
                "items": [_item("A"), _item("B")],
            },
            {
                "match_type": "internal",
                "confidence": "high",
                "count": 2,
                "titles": ["Card B", "Card C"],
                "items": [_item("B"), _item("C")],
            },
        ]

        with (
            patch.object(inventory_service, "get_hidden_combine_ids", return_value=set()),
            patch.object(inventory_service, "get_sold_item_ids", return_value=set()),
            patch.object(inventory_service, "find_duplicate_titles", return_value=[]),
            patch.object(inventory_service, "find_fuzzy_duplicates", return_value=fuzzy_raw),
        ):
            result = inventory_service.build_combinable_groups(cached)

        # The high-confidence internal group wins B; the medium title group
        # drops below two items and disappears.
        assert len(result["fuzzy_groups"]) == 1
        group = result["fuzzy_groups"][0]
        assert group["match_type"] == "internal"
        assert group["confidence"] == "high"
        ids = {group["primary"]["item_id"]} | {d["item_id"] for d in group["duplicates"]}
        assert ids == {"B", "C"}

    def test_confidence_passed_through(self):
        cached = {"items": [_item("A"), _item("B")]}
        fuzzy_raw = [
            {
                "match_type": "aspects",
                "confidence": "medium",
                "count": 2,
                "titles": ["Card A", "Card B"],
                "items": [_item("A"), _item("B")],
            }
        ]

        with (
            patch.object(inventory_service, "get_hidden_combine_ids", return_value=set()),
            patch.object(inventory_service, "get_sold_item_ids", return_value=set()),
            patch.object(inventory_service, "find_duplicate_titles", return_value=[]),
            patch.object(inventory_service, "find_fuzzy_duplicates", return_value=fuzzy_raw),
        ):
            result = inventory_service.build_combinable_groups(cached)

        assert result["fuzzy_groups"][0]["confidence"] == "medium"


# ---------------------------------------------------------------------------
# build_combinable_groups — reconcile against sold orders
# ---------------------------------------------------------------------------


class TestBuildCombinableGroupsReconcile:
    def test_drops_sold_item_and_reports_count(self):
        cached = {"items": [_item("A"), _item("B"), _item("SOLD")]}
        raw_exact = [{"title": "Card", "items": [_item("A"), _item("B"), _item("SOLD")]}]

        with (
            patch.object(inventory_service, "get_hidden_combine_ids", return_value=set()),
            patch.object(inventory_service, "get_sold_item_ids", return_value={"SOLD"}),
            patch.object(inventory_service, "find_duplicate_titles", return_value=raw_exact),
            patch.object(inventory_service, "find_fuzzy_duplicates", return_value=[]),
        ):
            result = inventory_service.build_combinable_groups(cached)

        assert result["sold_excluded"] == 1
        ids = {result["groups"][0]["primary"]["item_id"]} | {d["item_id"] for d in result["groups"][0]["duplicates"]}
        assert ids == {"A", "B"}
        assert "SOLD" not in ids

    def test_group_disappears_when_sold_removal_drops_below_two(self):
        cached = {"items": [_item("A"), _item("SOLD")]}
        raw_exact = [{"title": "Card", "items": [_item("A"), _item("SOLD")]}]

        with (
            patch.object(inventory_service, "get_hidden_combine_ids", return_value=set()),
            patch.object(inventory_service, "get_sold_item_ids", return_value={"SOLD"}),
            patch.object(inventory_service, "find_duplicate_titles", return_value=raw_exact),
            patch.object(inventory_service, "find_fuzzy_duplicates", return_value=[]),
        ):
            result = inventory_service.build_combinable_groups(cached)

        assert result["groups"] == []
        assert result["sold_excluded"] == 1


class TestBuildCombinableGroupsReuse:
    def test_reuses_result_until_an_input_changes(self):
        cached = {"items": [_item("A"), _item("B"), _item("C")]}
        raw_exact = [{"title": "Card", "items": [_item("A"), _item("B"), _item("C")]}]
        sold: set[str] = set()

        with (
            patch.object(inventory_service, "get_hidden_combine_ids", return_value=set()),
            patch.object(inventory_service, "get_sold_item_ids", side_effect=lambda: set(sold)),
            patch.object(inventory_service, "find_duplicate_titles", return_value=raw_exact) as exact,
            patch.object(inventory_service, "find_fuzzy_duplicates", return_value=[]),
        ):
            first = inventory_service.build_combinable_groups(cached)
            again = inventory_service.build_combinable_groups(cached)
            sold.add("C")
            after_sale = inventory_service.build_combinable_groups(cached)
            fresh_cache = inventory_service.build_combinable_groups({"items": list(cached["items"])})

        assert again is first
        assert first["sold_excluded"] == 0
        assert after_sale["sold_excluded"] == 1
        assert fresh_cache is not after_sale
        assert exact.call_count == 3


class TestBuildCombinableGroupsSelfPair:
    """A listing must never be offered to combine with itself.

    The cache can hold more than one row per item_id (a GetSellerList
    pagination artifact, or a multi-variation listing split per variant). Those
    rows share an item_id, so combining would end the listing against itself.
    """

    def test_same_item_id_does_not_form_group(self):
        # Same listing duplicated in the cache (the Feraligatr / Audino bug).
        raw_exact = [{"title": "Card X", "items": [_item("X", 4), _item("X", 4)]}]

        with (
            patch.object(inventory_service, "get_hidden_combine_ids", return_value=set()),
            patch.object(inventory_service, "get_sold_item_ids", return_value=set()),
            patch.object(inventory_service, "find_duplicate_titles", return_value=raw_exact),
            patch.object(inventory_service, "find_fuzzy_duplicates", return_value=[]),
        ):
            result = inventory_service.build_combinable_groups({"items": []})

        assert result["groups"] == []

    def test_distinct_item_ids_group_without_double_counting(self):
        # A real duplicate pair still groups; a stray repeat of one item_id
        # neither splits the listing nor inflates total_quantity.
        raw_exact = [{"title": "Card", "items": [_item("A", 4), _item("B", 4), _item("A", 4)]}]

        with (
            patch.object(inventory_service, "get_hidden_combine_ids", return_value=set()),
            patch.object(inventory_service, "get_sold_item_ids", return_value=set()),
            patch.object(inventory_service, "find_duplicate_titles", return_value=raw_exact),
            patch.object(inventory_service, "find_fuzzy_duplicates", return_value=[]),
        ):
            result = inventory_service.build_combinable_groups({"items": []})

        assert len(result["groups"]) == 1
        group = result["groups"][0]
        ids = {group["primary"]["item_id"]} | {d["item_id"] for d in group["duplicates"]}
        assert ids == {"A", "B"}
        assert group["total_quantity"] == 8  # 4 + 4, not 12


class TestFuzzyGroupTitlesMatchSurvivors:
    """A fuzzy group's ``titles`` must reflect only the surviving KEEP/END rows.

    find_fuzzy_duplicates builds ``titles`` from the raw match set. If one of
    those listings is later dropped (sold/hidden/exact/pagination), the title of
    the dropped listing must not linger in ``titles`` — otherwise the UI shows
    more "Different titles found" than there are listing rows.
    """

    def test_dropped_listing_title_removed_from_titles(self):
        keep_a = _item("A", title="Poliwag 30/196 Reverse Holo NM TCG")
        keep_b = _item("B", title="Poliwag - Lost Origin Reverse Holo 30/196 #60")
        sold = _item("SOLD", title="Poliwag - Lost Origin Reverse Holo 30/196")
        raw_fuzzy = [
            {
                "match_type": "aspects",
                "titles": sorted({keep_a["title"], keep_b["title"], sold["title"]}),
                "items": [keep_a, keep_b, sold],
            }
        ]

        with (
            patch.object(inventory_service, "get_hidden_combine_ids", return_value=set()),
            patch.object(inventory_service, "get_sold_item_ids", return_value={"SOLD"}),
            patch.object(inventory_service, "find_duplicate_titles", return_value=[]),
            patch.object(inventory_service, "find_fuzzy_duplicates", return_value=raw_fuzzy),
        ):
            result = inventory_service.build_combinable_groups({"items": []})

        assert len(result["fuzzy_groups"]) == 1
        group = result["fuzzy_groups"][0]
        ids = {group["primary"]["item_id"]} | {d["item_id"] for d in group["duplicates"]}
        assert ids == {"A", "B"}
        # The sold listing's title is gone; titles match the two surviving rows.
        assert group["titles"] == sorted({keep_a["title"], keep_b["title"]})
        assert sold["title"] not in group["titles"]


# ---------------------------------------------------------------------------
# combine_listings_flow — resilient against sold listings
# ---------------------------------------------------------------------------


class TestCombineListingsFlowResilient:
    async def test_sold_dup_excluded_from_ebay_but_reassigned_locally(self):
        cached = {"items": [_item("P", 2), _item("D1", 3), _item("D2", 1)]}
        combine_mock = AsyncMock(return_value={"primary": "P", "revised": 1, "ended": 1, "errors": 0, "results": []})

        with (
            patch.object(inventory_service, "get_sold_item_ids", return_value={"D2"}),
            patch.object(inventory_service, "combine_listings", combine_mock),
            patch.object(inventory_service, "location_exists", return_value=True),
            patch.object(inventory_service, "get_locations_for_item", return_value=[]),
            patch.object(inventory_service, "update_item_id") as update_mock,
        ):
            result = await inventory_service.combine_listings_flow("P", ["D1", "D2"], cached)

        # eBay only revises/ends the still-active listings; phantom qty from D2 excluded.
        combine_mock.assert_awaited_once_with("P", ["D1"], 5)
        # Both dups reassigned locally — including the already-sold one.
        reassigned = {call.args[0] for call in update_mock.call_args_list}
        assert reassigned == {"D1", "D2"}
        assert result["already_sold"] == ["D2"]
        assert result["new_quantity"] == 5

    async def test_sold_primary_promotes_active_dup(self):
        cached = {"items": [_item("P", 2), _item("D1", 3)]}
        combine_mock = AsyncMock(return_value={"primary": "D1", "revised": 1, "ended": 0, "errors": 0, "results": []})

        with (
            patch.object(inventory_service, "get_sold_item_ids", return_value={"P"}),
            patch.object(inventory_service, "combine_listings", combine_mock),
            patch.object(inventory_service, "location_exists", return_value=True),
            patch.object(inventory_service, "get_locations_for_item", return_value=[]),
            patch.object(inventory_service, "update_item_id") as update_mock,
        ):
            result = await inventory_service.combine_listings_flow("P", ["D1"], cached)

        # D1 promoted to primary; only its qty counts; old sold primary not revised.
        combine_mock.assert_awaited_once_with("D1", [], 3)
        assert result["primary"] == "D1"
        reassigned = {call.args[0] for call in update_mock.call_args_list}
        assert reassigned == {"P"}
        assert result["already_sold"] == ["P"]

    async def test_all_sold_returns_error_without_calling_ebay(self):
        cached = {"items": [_item("P", 1), _item("D1", 1)]}
        combine_mock = AsyncMock()

        with (
            patch.object(inventory_service, "get_sold_item_ids", return_value={"P", "D1"}),
            patch.object(inventory_service, "combine_listings", combine_mock),
            patch.object(inventory_service, "update_item_id"),
        ):
            result = await inventory_service.combine_listings_flow("P", ["D1"], cached)

        assert "error" in result
        combine_mock.assert_not_awaited()


# ---------------------------------------------------------------------------
# _is_already_ended_error
# ---------------------------------------------------------------------------


class TestIsAlreadyEndedError:
    def test_matches_ended_messages(self):
        assert _is_already_ended_error("The listing has ended.")
        assert _is_already_ended_error("Auction has been closed")
        assert _is_already_ended_error("This listing has already been ended.")

    def test_ignores_unrelated_errors(self):
        assert not _is_already_ended_error("Call usage limit has been reached")
        assert not _is_already_ended_error("Invalid token")
        assert not _is_already_ended_error("")
