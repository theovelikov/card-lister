"""relist_inventory_listing relists an Inventory-API-managed listing by
withdrawing its offer and re-publishing — never deleting the inventory item.

This is the fix for the "0 relisted" orphan bug: the old refresh path ended
inventory-managed listings via end_listing's fallback (which DELETES the item)
and then failed the Trading relist, stranding them. The republish path keeps the
item + stock and mints a fresh listingId.
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import ebay_trading_listings as tl
from app.services.listing_credits.recorder import CreditCapExceeded


@pytest.fixture(autouse=True)
def credit_gate():
    with patch("app.services.listing_credits.recorder.spend_gate", AsyncMock()) as gate:
        yield gate


def _resp(status, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status
    r.json = MagicMock(return_value=json_data if json_data is not None else {})
    r.text = text
    return r


class _ACM:
    """Minimal async context manager so `async with httpx.AsyncClient()` yields
    our mock client."""

    def __init__(self, client):
        self._client = client

    async def __aenter__(self):
        return self._client

    async def __aexit__(self, *_a):
        return False


_OFFER = {"offerId": "OFF1", "listing": {"listingId": "A"}, "status": "PUBLISHED"}


def _patches(client, publish):
    return (
        patch.object(tl, "get_user_token", AsyncMock(return_value="tok")),
        patch("app.services.ebay_trading_listings.httpx.AsyncClient", return_value=_ACM(client)),
        patch("app.services.ebay_constants.base_url", return_value="https://api"),
        patch("app.services.ebay_constants.headers", return_value={}),
        patch("app.services.ebay_inventory_primitives._publish_offer", publish),
    )


async def test_withdraws_and_republishes_without_deleting_item():
    client = MagicMock()
    client.get = AsyncMock(return_value=_resp(200, {"offers": [dict(_OFFER)]}))
    client.post = AsyncMock(return_value=_resp(200))
    client.delete = AsyncMock(return_value=_resp(200))
    publish = AsyncMock(return_value="NEW")

    p = _patches(client, publish)
    with p[0], p[1], p[2], p[3], p[4]:
        res = await tl.relist_inventory_listing("A", cached_item={"sku": "SKU1"})

    assert res["status"] == "relisted"
    assert res["new_item_id"] == "NEW"
    assert res["old_item_id"] == "A"
    # Withdrew the offer, re-published it, and NEVER deleted the inventory item.
    assert client.post.await_count == 1
    assert client.post.await_args.args[0].endswith("/offer/OFF1/withdraw")
    client.delete.assert_not_called()
    # The republish is attributed to the refresher so its listing-credit spend
    # lands in that sub-budget rather than the general pool.
    publish.assert_awaited_once_with(
        client,
        "tok",
        "OFF1",
        sku="SKU1",
        credit_source="refresher",
        credit_preflighted=True,
    )


async def test_credit_gate_runs_before_withdraw(credit_gate):
    client = MagicMock()
    client.get = AsyncMock(return_value=_resp(200, {"offers": [dict(_OFFER)]}))
    client.post = AsyncMock()
    publish = AsyncMock()
    credit_gate.side_effect = CreditCapExceeded(1, 0, "2026-09")

    p = _patches(client, publish)
    with p[0], p[1], p[2], p[3], p[4], pytest.raises(CreditCapExceeded):
        await tl.relist_inventory_listing("A", cached_item={"sku": "SKU1"})

    client.post.assert_not_awaited()
    publish.assert_not_awaited()


async def test_no_offer_means_not_inventory_and_never_withdraws():
    client = MagicMock()
    client.get = AsyncMock(return_value=_resp(200, {"offers": []}))
    client.post = AsyncMock()
    client.delete = AsyncMock()
    publish = AsyncMock()

    p = _patches(client, publish)
    with p[0], p[1], p[2], p[3], p[4]:
        res = await tl.relist_inventory_listing("A", cached_item={"sku": "SKU1"})

    assert res["status"] == "skipped"
    assert res["not_inventory"] is True
    client.post.assert_not_called()  # nothing was ended
    publish.assert_not_called()


async def test_offer_for_different_listing_is_ghost_and_never_withdraws():
    # The SKU's offer backs a DIFFERENT live listing: this item_id was already
    # relisted and the cache entry being refreshed is a resurrected ghost.
    # Withdrawing offers[0] here would end the live replacement (the 2026-07-12
    # double-relist incident) — the only safe move is to skip.
    client = MagicMock()
    client.get = AsyncMock(
        return_value=_resp(200, {"offers": [{"offerId": "OFF1", "listing": {"listingId": "B"}, "status": "PUBLISHED"}]})
    )
    client.post = AsyncMock()
    client.delete = AsyncMock()
    publish = AsyncMock()

    p = _patches(client, publish)
    with p[0], p[1], p[2], p[3], p[4]:
        res = await tl.relist_inventory_listing("A", cached_item={"sku": "SKU1"})

    assert res["status"] == "skipped"
    assert res["already_refreshed"] is True
    client.post.assert_not_called()  # nothing withdrawn
    publish.assert_not_called()


async def test_sku_shared_with_an_ended_inventory_listing_goes_the_trading_way():
    client = MagicMock()
    client.get = AsyncMock(
        return_value=_resp(
            200,
            {"offers": [{"offerId": "OFF1", "listing": {"listingId": "B", "listingStatus": "ENDED"}}]},
        )
    )
    client.post = AsyncMock()
    publish = AsyncMock()

    p = _patches(client, publish)
    with p[0], p[1], p[2], p[3], p[4]:
        res = await tl.relist_inventory_listing("A", cached_item={"sku": "Box 1 - 12-68"})

    assert res == {"old_item_id": "A", "status": "skipped", "not_inventory": True}
    client.post.assert_not_called()
    publish.assert_not_called()


async def test_dangling_offer_without_listing_id_still_recovers():
    # An offer with no listingId (a prior run withdrew but failed to republish)
    # has no live listing to kill — publishing it IS the recovery, so the
    # ghost guard must not block this case.
    client = MagicMock()
    client.get = AsyncMock(return_value=_resp(200, {"offers": [{"offerId": "OFF1", "status": "UNPUBLISHED"}]}))
    client.post = AsyncMock(return_value=_resp(200))
    client.delete = AsyncMock()
    publish = AsyncMock(return_value="NEW")

    p = _patches(client, publish)
    with p[0], p[1], p[2], p[3], p[4]:
        res = await tl.relist_inventory_listing("A", cached_item={"sku": "SKU1"})

    assert res["status"] == "relisted"
    assert res["new_item_id"] == "NEW"
    client.delete.assert_not_called()


async def test_republish_failure_retries_once_then_reports_recoverable():
    client = MagicMock()
    client.get = AsyncMock(return_value=_resp(200, {"offers": [dict(_OFFER)]}))
    client.post = AsyncMock(return_value=_resp(200))
    client.delete = AsyncMock()
    publish = AsyncMock(side_effect=RuntimeError("publish 500"))

    p = _patches(client, publish)
    with p[0], p[1], p[2], p[3], p[4]:
        res = await tl.relist_inventory_listing("A", cached_item={"sku": "SKU1"})

    assert res["status"] == "error"
    assert res["ended_but_not_relisted"] is True
    assert publish.await_count == 2  # retried once
    client.delete.assert_not_called()  # item survives, so it's recoverable
