"""Tests for app.services.ebay_pricing."""

from __future__ import annotations

import asyncio

import pytest
import respx

from app.services.ebay_pricing import (
    BROWSE_SEARCH_URL,
    INSIGHTS_SEARCH_URL,
    TOKEN_URL,
    _build_search_url,
    _extract_prices,
    _parse_browse_item,
    _parse_insights_item,
    _token_cache,
    lookup_ebay_prices,
    search_ebay_listings,
)

# ---------- _build_search_url ----------


def test_build_search_url_active():
    url = _build_search_url("Pikachu Base Set")
    assert "ebay.com/sch" in url
    assert "Pikachu+Base+Set" in url or "Pikachu%20Base%20Set" in url
    assert "LH_Sold" not in url


def test_build_search_url_sold():
    url = _build_search_url("Pikachu Base Set", sold=True)
    assert "LH_Sold=1" in url
    assert "LH_Complete=1" in url


# ---------- _extract_prices ----------


def test_extract_prices_missing_key():
    items = [
        {"price": {"value": "10.00"}},
        {"other_field": "blah"},
        {"price": {}},
    ]
    result = _extract_prices(items, "price")
    assert result == [10.00]


def test_extract_prices_invalid_value():
    items = [
        {"price": {"value": "not-a-number"}},
        {"price": {"value": "5.00"}},
    ]
    result = _extract_prices(items, "price")
    assert result == [5.00]


# ---------- _parse_browse_item ----------


def test_parse_browse_item_full():
    item = {
        "title": "Pikachu Base Set 25/102 NM",
        "price": {"value": "12.99", "currency": "USD"},
        "shippingOptions": [{"shippingCost": {"value": "1.50"}}],
        "condition": "Near Mint or Better",
        "thumbnailImages": [{"imageUrl": "https://img.ebay.com/thumb.jpg"}],
        "itemWebUrl": "https://www.ebay.com/itm/123",
        "seller": {"username": "cardshop99"},
        "itemCreationDate": "2025-01-15T00:00:00Z",
    }
    listing = _parse_browse_item(item)
    assert listing is not None
    assert listing.title == "Pikachu Base Set 25/102 NM"
    assert listing.price == 12.99
    assert listing.shipping_cost == 1.50
    assert listing.condition == "Near Mint or Better"
    assert listing.image_url == "https://img.ebay.com/thumb.jpg"
    assert listing.item_url == "https://www.ebay.com/itm/123"
    assert listing.seller_name == "cardshop99"


def test_parse_browse_item_no_price():
    item = {"title": "Pikachu", "price": {}}
    assert _parse_browse_item(item) is None


def test_parse_browse_item_invalid_price():
    item = {"title": "Pikachu", "price": {"value": "N/A"}}
    assert _parse_browse_item(item) is None


def test_parse_browse_item_no_shipping():
    item = {
        "title": "Pikachu",
        "price": {"value": "5.00"},
        "condition": "Used",
        "image": {"imageUrl": "https://img.ebay.com/image.jpg"},
        "itemWebUrl": "https://www.ebay.com/itm/456",
    }
    listing = _parse_browse_item(item)
    assert listing is not None
    assert listing.shipping_cost is None
    assert listing.image_url == "https://img.ebay.com/image.jpg"


# ---------- _parse_insights_item ----------


def test_parse_insights_item_full():
    item = {
        "title": "Pikachu Base Set 25/102",
        "lastSoldPrice": {"value": "11.00"},
        "condition": "Pre-Owned",
        "image": {"imageUrl": "https://img.ebay.com/sold.jpg"},
        "seller": {"username": "seller123"},
        "lastSoldDate": "2025-01-10T00:00:00Z",
    }
    listing = _parse_insights_item(item)
    assert listing is not None
    assert listing.price == 11.00
    assert listing.sold_date == "2025-01-10T00:00:00Z"
    assert listing.item_url == ""


def test_parse_insights_item_no_price():
    item = {"title": "Pikachu", "lastSoldPrice": {}}
    assert _parse_insights_item(item) is None


# ---------- lookup_ebay_prices (integration with respx) ----------


@pytest.fixture(autouse=True)
def _clear_token_cache():
    """Clear the token cache before each test."""
    _token_cache.clear()
    yield
    _token_cache.clear()


@respx.mock
def test_lookup_ebay_prices_no_credentials():
    """Without eBay credentials, api_available should be False."""
    from unittest.mock import AsyncMock, patch

    with (
        patch("app.services.ebay_pricing.settings") as mock_settings,
        patch("app.services.ebay_pricing.stored_ebay_keys", return_value={}),
        patch("app.services.ebay_auth.get_user_token", AsyncMock(return_value=None)),
    ):
        mock_settings.ebay_client_id = ""
        mock_settings.ebay_client_secret = ""

        result = asyncio.run(lookup_ebay_prices("Pikachu"))

    assert result.api_available is False
    assert result.q == "Pikachu"
    assert result.search_url != ""
    assert result.sold_url != ""


@respx.mock
def test_lookup_ebay_prices_with_api():
    """With valid credentials and API responses, prices should be aggregated."""
    from unittest.mock import patch

    with patch("app.services.ebay_pricing.settings") as mock_settings:
        mock_settings.ebay_client_id = "test-id"
        mock_settings.ebay_client_secret = "test-secret"

        # Mock token endpoint (called twice: once for browse, once for insights)
        respx.post(TOKEN_URL).respond(
            json={"access_token": "test-token", "expires_in": 7200},
        )

        # Mock Browse API
        respx.get(BROWSE_SEARCH_URL).respond(
            json={
                "total": 3,
                "itemSummaries": [
                    {"price": {"value": "5.00"}},
                    {"price": {"value": "10.00"}},
                    {"price": {"value": "15.00"}},
                ],
            }
        )

        # Mock Insights API
        respx.get(INSIGHTS_SEARCH_URL).respond(
            json={
                "total": 2,
                "itemSales": [
                    {"lastSoldPrice": {"value": "8.00"}},
                    {"lastSoldPrice": {"value": "12.00"}},
                ],
            }
        )

        result = asyncio.run(lookup_ebay_prices("Pikachu Base Set"))

    assert result.api_available is True
    assert result.active_listings == 3
    assert result.active_low == 5.00
    assert result.active_high == 15.00
    assert result.active_median == 10.00
    assert result.active_floor == 5.00  # 20th-percentile low-end estimate
    assert result.sold_count == 2
    assert result.sold_low == 8.00
    assert result.sold_avg == 10.00
    assert result.sold_median == 10.00


@respx.mock
def test_lookup_ebay_prices_api_error():
    """When the API returns an error, should still produce a result with counts at 0."""
    from unittest.mock import patch

    with patch("app.services.ebay_pricing.settings") as mock_settings:
        mock_settings.ebay_client_id = "test-id"
        mock_settings.ebay_client_secret = "test-secret"

        respx.post(TOKEN_URL).respond(
            json={"access_token": "test-token", "expires_in": 7200},
        )
        respx.get(BROWSE_SEARCH_URL).respond(status_code=500)
        respx.get(INSIGHTS_SEARCH_URL).respond(status_code=500)

        result = asyncio.run(lookup_ebay_prices("Pikachu"))

    assert result.api_available is True  # token was obtained
    assert result.active_listings == 0
    assert result.active_low is None


# ---------- search_ebay_listings ----------


@respx.mock
def test_search_ebay_listings_no_credentials():
    from unittest.mock import patch

    with patch("app.services.ebay_pricing.settings") as mock_settings:
        mock_settings.ebay_client_id = ""
        mock_settings.ebay_client_secret = ""

        result = asyncio.run(search_ebay_listings("Pikachu", sold=False, limit=10))

    assert result.api_available is False
    assert result.listings == []
    assert "ebay.com" in result.search_url


@respx.mock
def test_browse_uses_signed_in_user_token_without_app_keys():
    from unittest.mock import AsyncMock, patch

    browse = respx.get(BROWSE_SEARCH_URL).respond(json={"total": 1, "itemSummaries": [{"price": {"value": "4.00"}}]})
    respx.get(INSIGHTS_SEARCH_URL).respond(status_code=403)
    with (
        patch("app.services.ebay_pricing.settings") as mock_settings,
        patch("app.services.ebay_pricing.stored_ebay_keys", return_value={}),
        patch("app.services.ebay_auth.get_user_token", AsyncMock(return_value="user-token")),
    ):
        mock_settings.ebay_client_id = ""
        mock_settings.ebay_client_secret = ""
        result = asyncio.run(lookup_ebay_prices("Pikachu"))

    assert result.api_available is True
    assert result.active_listings == 1
    assert browse.calls.last.request.headers["Authorization"] == "Bearer user-token"


@respx.mock
def test_keys_saved_in_the_app_are_used_for_app_tokens():
    from unittest.mock import patch

    token = respx.post(TOKEN_URL).respond(json={"access_token": "app-token", "expires_in": 7200})
    respx.get(BROWSE_SEARCH_URL).respond(json={"total": 0, "itemSummaries": []})
    respx.get(INSIGHTS_SEARCH_URL).respond(json={"total": 0, "itemSales": []})
    with (
        patch("app.services.ebay_pricing.settings") as mock_settings,
        patch(
            "app.services.ebay_pricing.stored_ebay_keys",
            return_value={"client_id": "saved-id", "client_secret": "saved-secret"},
        ),
    ):
        mock_settings.ebay_client_id = ""
        mock_settings.ebay_client_secret = ""
        result = asyncio.run(lookup_ebay_prices("Pikachu"))

    assert result.api_available is True
    assert token.called
