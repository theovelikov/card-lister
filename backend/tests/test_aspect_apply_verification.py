"""Aspect fixes are only successful after a live eBay read confirms them."""

from unittest.mock import AsyncMock, patch

from app.routers.inventory.listing_health import (
    AspectApplyRequest,
    AspectFixItem,
    aspect_audit_apply_endpoint,
)


async def test_aspect_apply_reports_only_verified_fix():
    body = AspectApplyRequest(fixes=[AspectFixItem(item_id="1", specifics={"Language": "Japanese"})])
    with (
        patch(
            "app.services.ebay_trading_api.revise_listing",
            AsyncMock(return_value={"status": "revised"}),
        ),
        patch(
            "app.services.ebay_trading_api.get_item",
            AsyncMock(return_value={"aspects": {"Language": "Japanese"}}),
        ),
    ):
        result = await aspect_audit_apply_endpoint(body)

    assert result["applied"] == 1
    assert result["errors"] == 0
    assert result["results"] == [{"item_id": "1", "status": "applied"}]


async def test_aspect_apply_keeps_unretained_fix_as_error():
    body = AspectApplyRequest(fixes=[AspectFixItem(item_id="1", specifics={"Language": "Japanese"})])
    with (
        patch(
            "app.services.ebay_trading_api.revise_listing",
            AsyncMock(return_value={"status": "revised"}),
        ),
        patch(
            "app.services.ebay_trading_api.get_item",
            AsyncMock(return_value={"aspects": {"Language": "English"}}),
        ),
    ):
        result = await aspect_audit_apply_endpoint(body)

    assert result["applied"] == 0
    assert result["errors"] == 1
    assert result["results"][0]["status"] == "error"
    assert "Language" in result["results"][0]["error"]
