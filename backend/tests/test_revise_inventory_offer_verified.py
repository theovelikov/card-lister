"""A price/quantity update via the Inventory API must only report success when
eBay actually accepted the offer change.

Regression: the offer PUT was fire-and-forget and a skipped/failed offer update
still returned status="revised". That made a price update look successful when
eBay never changed — the Price Audit cleared the row, the next sync restored the
old price, and the card kept getting re-flagged ("the UI is lying").
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import ebay_trading_revise as rev


def _resp(status, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status
    r.json = MagicMock(return_value=json_data if json_data is not None else {})
    r.text = text
    return r


async def _passthrough(thunk, **_kwargs):
    return await thunk()


async def _revise_price(get_responses, put_responses, price=2.99):
    """Run _revise_via_inventory_api with mocked httpx GET/PUT sequences."""
    client = MagicMock()
    client.get = AsyncMock(side_effect=get_responses)
    client.put = AsyncMock(side_effect=put_responses)
    cache = {"items": [{"item_id": "A", "sku": "SKU1"}]}
    # base_url / headers are imported lazily inside the function from ebay_constants.
    with (
        patch("app.services.ebay_inventory_cache.load_cache", return_value=cache),
        patch.object(rev, "request_with_retries", _passthrough),
        patch("app.services.ebay_constants.base_url", return_value="https://api"),
        patch("app.services.ebay_constants.headers", return_value={}),
    ):
        return await rev._revise_via_inventory_api(client, "tok", "A", price=price), client


_INV_ITEM_OK = {"product": {"title": "Pikachu"}, "availability": {}}
_OFFER = {
    "offerId": "OFF1",
    "pricingSummary": {"price": {"value": "3.99", "currency": "USD"}},
    "listing": {"listingId": "A", "listingStatus": "ACTIVE"},
    "status": "PUBLISHED",
}


async def test_offer_put_rejected_returns_error():
    result, _ = await _revise_price(
        get_responses=[_resp(200, _INV_ITEM_OK), _resp(200, {"offers": [dict(_OFFER)]})],
        put_responses=[_resp(400, text="invalid offer")],
    )
    assert result["status"] == "error"
    assert "offer update failed" in result["error"].lower()


async def test_no_offer_found_returns_error():
    result, _ = await _revise_price(
        get_responses=[_resp(200, _INV_ITEM_OK), _resp(200, {"offers": []})],
        put_responses=[],
    )
    assert result["status"] == "error"
    assert "no ebay offer" in result["error"].lower()


async def test_offer_lookup_failure_returns_error():
    result, _ = await _revise_price(
        get_responses=[_resp(200, _INV_ITEM_OK), _resp(500, text="server error")],
        put_responses=[],
    )
    assert result["status"] == "error"
    assert "offer lookup failed" in result["error"].lower()


async def test_successful_price_update_is_revised():
    result, client = await _revise_price(
        get_responses=[_resp(200, _INV_ITEM_OK), _resp(200, {"offers": [dict(_OFFER)]})],
        put_responses=[_resp(204)],
    )
    assert result["status"] == "revised"
    assert result["changed"] is True
    # The PUT must carry the new price and drop read-only fields eBay rejects.
    put_payload = client.put.call_args.kwargs["json"]
    assert put_payload["pricingSummary"]["price"]["value"] == "2.99"
    assert "listing" not in put_payload
    assert "status" not in put_payload
