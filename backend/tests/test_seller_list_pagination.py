"""Every page eBay says exists must actually be requested.

``GetSellerList`` recomputes ``TotalNumberOfPages`` on every response, and a full
fetch runs ~12 minutes. Listings ending mid-fetch shrink that number, so reading
it from each page could end the loop early — on a 50-page account, exiting one
page short silently discards up to 200 live listings, whose inventory rows then
read as orphans. The 2026-08-12 sync parsed 8797 of 9932 entries.
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.ebay_inventory_cache import fetch as fetch_mod
from app.services.ebay_trading_xml import EBAY_XML_NS


def _page_xml(*, total_pages: int, total_entries: int, item_ids: list[str]) -> str:
    items = "".join(
        f"<Item><ItemID>{iid}</ItemID><Title>T</Title><SKU>S{iid}</SKU><Quantity>1</Quantity>"
        f"<SellingStatus><CurrentPrice>1.0</CurrentPrice><QuantitySold>0</QuantitySold>"
        f"<ListingStatus>Active</ListingStatus></SellingStatus></Item>"
        for iid in item_ids
    )
    return (
        f'<?xml version="1.0"?><GetSellerListResponse xmlns="{EBAY_XML_NS}">'
        f"<Ack>Success</Ack>"
        f"<PaginationResult><TotalNumberOfPages>{total_pages}</TotalNumberOfPages>"
        f"<TotalNumberOfEntries>{total_entries}</TotalNumberOfEntries></PaginationResult>"
        f"<ItemArray>{items}</ItemArray>"
        f"</GetSellerListResponse>"
    )


class _Resp:
    status_code = 200

    def __init__(self, text):
        self.text = text


async def _run_fetch(pages: list[str]) -> tuple[dict, list[int]]:
    """Drive the fetch loop over canned pages; returns (cache_data, pages_requested)."""
    requested: list[int] = []

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, content=None, timeout=None):
            body = content.decode() if isinstance(content, bytes) else content
            page = int(body.split("<PageNumber>")[1].split("</PageNumber>")[0])
            requested.append(page)
            return _Resp(pages[page - 1] if page <= len(pages) else pages[-1])

    saved: dict = {}

    with (
        patch.object(fetch_mod, "get_user_token", AsyncMock(return_value="tok")),
        patch.object(fetch_mod.httpx, "AsyncClient", _Client),
        patch.object(fetch_mod, "_load_aspects_cache", return_value={"S1": {}}),
        patch.object(fetch_mod, "_save_aspects_cache"),
        patch.object(fetch_mod, "_load_condition_cache", return_value={}),
        patch.object(fetch_mod, "_save_condition_cache"),
        patch.object(fetch_mod, "_fetch_condition_descriptors", AsyncMock(return_value={})),
        patch.object(fetch_mod, "_enrich_from_card_db", side_effect=lambda items, *a, **k: items),
        patch.object(fetch_mod, "refresh_active_ids", AsyncMock(side_effect=RuntimeError("no oracle"))),
        patch.object(fetch_mod, "load_active_ids", return_value=None),
        patch.object(fetch_mod, "load_cache", return_value=None),
        patch.object(fetch_mod, "_carry_forward_dropped_active", AsyncMock(side_effect=lambda old, items: items)),
        patch.object(fetch_mod, "_rescue_missing_active_listings", AsyncMock(side_effect=lambda items, ids: items)),
        patch.object(fetch_mod, "_verify_disagreeing_quantities", AsyncMock(side_effect=lambda items: items)),
        patch.object(fetch_mod, "reconcile_snapshot"),
        patch.object(fetch_mod, "save_cache", side_effect=lambda d: saved.update(d)),
        patch.object(fetch_mod, "_cache_file", return_value=Path("/tmp/does-not-exist.json")),
    ):
        await fetch_mod._fetch_and_cache_inventory()
    return saved, requested


@pytest.mark.asyncio
async def test_a_shrinking_page_count_does_not_end_the_fetch_early():
    """eBay reports 3 pages, then drops to 2 while we are mid-fetch. Page 3 is
    still ours to read — the listings on it did not stop existing."""
    pages = [
        _page_xml(total_pages=3, total_entries=3, item_ids=["1"]),
        _page_xml(total_pages=2, total_entries=2, item_ids=["2"]),
        _page_xml(total_pages=2, total_entries=2, item_ids=["3"]),
    ]
    saved, requested = await _run_fetch(pages)
    assert requested == [1, 2, 3]
    assert {i["item_id"] for i in saved["items"]} == {"1", "2", "3"}


@pytest.mark.asyncio
async def test_an_item_less_page_is_recorded_not_silently_skipped(caplog):
    """A throttled page answers Ack=Success with no ItemArray. That used to be
    indistinguishable from an empty one, so 200-listing holes left no trace."""
    pages = [
        _page_xml(total_pages=2, total_entries=2, item_ids=["1"]),
        _page_xml(total_pages=2, total_entries=2, item_ids=[]),
    ]
    with caplog.at_level("WARNING"):
        saved, requested = await _run_fetch(pages)
    assert requested == [1, 2]
    assert [i["item_id"] for i in saved["items"]] == ["1"]
    assert "page 2/2 returned no items" in caplog.text
    # And the gap versus eBay's own count is stated out loud.
    assert "shortfall" in caplog.text
