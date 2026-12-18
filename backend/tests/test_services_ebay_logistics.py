import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from app.services import ebay_logistics


def test_logistics_urls_use_beta_api_version(monkeypatch):
    monkeypatch.setattr(ebay_logistics, "_base_url", lambda: "https://api.ebay.test")

    assert ebay_logistics._shipping_quote_url() == ("https://api.ebay.test/sell/logistics/v1_beta/shipping_quote")
    assert ebay_logistics._create_shipment_url() == (
        "https://api.ebay.test/sell/logistics/v1_beta/shipment/create_from_shipping_quote"
    )
    assert ebay_logistics._shipment_url("shipment-id") == (
        "https://api.ebay.test/sell/logistics/v1_beta/shipment/shipment-id"
    )
    assert ebay_logistics._download_label_url("shipment-id") == (
        "https://api.ebay.test/sell/logistics/v1_beta/shipment/shipment-id/download_label_file"
    )


@respx.mock
def test_missing_label_access_gives_a_plain_message(monkeypatch):
    monkeypatch.setattr(ebay_logistics, "_base_url", lambda: "https://api.ebay.test")
    monkeypatch.setattr(ebay_logistics, "get_user_token", AsyncMock(return_value="tok"))
    monkeypatch.setattr(
        "app.db.orders_db.get_order",
        lambda order_id: {"order_id": order_id, "ebay_order_id": order_id, "ship_to_name": "Ash"},
    )
    respx.post("https://api.ebay.test/sell/logistics/v1_beta/shipping_quote").mock(
        return_value=httpx.Response(403, json={"errors": [{"errorId": 1100, "message": "Insufficient permissions"}]})
    )

    with pytest.raises(ebay_logistics.LogisticsAccessError) as caught:
        asyncio.run(ebay_logistics.create_label_for_orders(["o1"]))

    assert caught.value.detail == ebay_logistics.LOGISTICS_UNAVAILABLE
    assert "errorId" not in caught.value.detail
