"""revise_listing's ``quantity`` is the desired AVAILABLE count.

Both eBay Trading revise ``Item.Quantity`` and Inventory API
``availableQuantity`` accept the desired available count. eBay adds prior sales
internally to the total returned by GetItem/GetSellerList.
"""

import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import ebay_trading_revise as rev

# Contains INVENTORY_ITEM_ERROR ("not allowed for inventory items") so the
# Trading attempt falls back to the Inventory API.
_INV_ERR = {"status": "error", "error": "Quantity is not allowed for inventory items"}


def _cache(sold_by_id):
    return {"items": [{"item_id": iid, "quantity_sold": s} for iid, s in sold_by_id.items()]}


@contextmanager
def _patched(cache, revise_item_ret):
    revise_item = AsyncMock(return_value=revise_item_ret)
    inv_api = AsyncMock(return_value={"status": "revised"})
    update_cache = MagicMock()
    with (
        patch.object(rev, "get_user_token", AsyncMock(return_value="tok")),
        patch.object(rev, "revise_item", revise_item),
        patch.object(rev, "_revise_via_inventory_api", inv_api),
        patch.object(rev, "_update_cache_item", update_cache),
        patch("app.services.ebay_inventory_cache.load_cache", return_value=cache),
        # Neutralise the learned-channel store: these tests assert on the
        # Trading-path quantity math, so keep every call on the Trading path and
        # don't touch the real inventory DB.
        patch("app.db.listing_channel.get_channel", return_value=None),
        patch("app.db.listing_channel.set_channel"),
        patch("app.db.listing_channel.clear_channel"),
    ):
        yield revise_item, inv_api, update_cache


async def test_trading_quantity_is_available_not_total():
    """11 available + 2 already sold → send 11; eBay adds sold internally."""
    with _patched(_cache({"A": 2}), {"status": "revised"}) as (revise_item, _inv, _u):
        await rev.revise_listing("A", quantity=11)
    _, kwargs = revise_item.call_args
    assert kwargs["quantity"] == 11


async def test_cache_stores_available_not_total():
    """The local cache keeps the AVAILABLE value, not the inflated Trading total."""
    with _patched(_cache({"A": 2}), {"status": "revised"}) as (_ri, _inv, update_cache):
        await rev.revise_listing("A", quantity=11)
    _, kwargs = update_cache.call_args
    assert kwargs["quantity"] == 11


async def test_inventory_api_path_uses_available():
    """When the Trading path bounces to the Inventory API, availableQuantity stays available."""
    with _patched(_cache({"A": 2}), _INV_ERR) as (_ri, inv_api, _u):
        await rev.revise_listing("A", quantity=11)
    inv_api.assert_awaited_once()
    _, kwargs = inv_api.call_args
    assert kwargs["quantity"] == 11


async def test_explicit_quantity_sold_is_not_double_counted():
    """Live sold data is accepted for compatibility but never added."""
    with _patched(_cache({"A": 0}), {"status": "revised"}) as (revise_item, _inv, _u):
        await rev.revise_listing("A", quantity=11, quantity_sold=2)
    _, kwargs = revise_item.call_args
    assert kwargs["quantity"] == 11


async def test_quantity_none_is_untouched():
    """Title-only revise (no quantity) must not invent a Quantity field."""
    with _patched(_cache({"A": 2}), {"status": "revised"}) as (revise_item, _inv, _u):
        await rev.revise_listing("A", title="New Title")
    _, kwargs = revise_item.call_args
    assert kwargs["quantity"] is None
