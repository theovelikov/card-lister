from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import respx

from app.services import ebay_account
from app.services.listing_location import ListingSetupError

BASE = "https://api.ebay.test"
LOCATION_URL = f"{BASE}/sell/inventory/v1/location/cardlister-default"


def _run(city_state: str, postal_code: str):
    with (
        patch.object(ebay_account, "_base_url", return_value=BASE),
        patch.object(ebay_account, "require_user_token", new_callable=AsyncMock, return_value="tok"),
        patch.object(
            ebay_account,
            "refresh_policies",
            new_callable=AsyncMock,
            return_value={"inventory_locations": [{"id": "cardlister-default", "name": "Card Lister"}]},
        ),
    ):
        return asyncio.run(ebay_account.create_default_location(city_state, postal_code))


@respx.mock
def test_creates_a_warehouse_location_from_city_and_zip():
    route = respx.post(LOCATION_URL).mock(return_value=httpx.Response(204))

    result = _run("Springfield, IL", "62701")

    sent = json.loads(route.calls.last.request.content)
    assert sent["location"]["address"] == {
        "postalCode": "62701",
        "country": "US",
        "city": "Springfield",
        "stateOrProvince": "IL",
    }
    assert sent["locationTypes"] == ["WAREHOUSE"]
    assert result["merchant_location_key"] == "cardlister-default"
    assert result["inventory_locations"][0]["id"] == "cardlister-default"


@respx.mock
def test_existing_location_is_reused():
    respx.post(LOCATION_URL).mock(return_value=httpx.Response(409, json={"errors": [{"errorId": 25803}]}))

    assert _run("", "62701")["merchant_location_key"] == "cardlister-default"


@respx.mock
def test_ebay_rejection_is_reported_plainly():
    respx.post(LOCATION_URL).mock(
        return_value=httpx.Response(400, json={"errors": [{"message": "Invalid postal code"}]})
    )

    with pytest.raises(RuntimeError, match="Invalid postal code"):
        _run("", "00000")


def test_missing_zip_never_calls_ebay():
    with (
        patch.object(ebay_account, "item_location", return_value=("Springfield, IL", "")),
        patch.object(ebay_account, "require_user_token", new_callable=AsyncMock) as token,
        pytest.raises(ListingSetupError, match="ZIP"),
    ):
        asyncio.run(ebay_account.create_default_location("Springfield, IL", ""))
    token.assert_not_awaited()
