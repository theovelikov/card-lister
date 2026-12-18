"""Tests for parallel order pagination and stale-aware caching in ebay_orders."""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest

from app.services import ebay_orders


def _order(oid: str) -> dict:
    return {
        "orderId": oid,
        "orderFulfillmentStatus": "NOT_STARTED",
        "orderPaymentStatus": "PAID",
        "lineItems": [{"legacyItemId": f"i{oid}", "lineItemId": f"l{oid}", "quantity": 1}],
        "pricingSummary": {"total": {"value": "1.00"}},
    }


@pytest.fixture
def _isolate_cache(tmp_path, monkeypatch):
    """Point the orders cache file at a temp location so tests don't collide."""
    cache = ebay_orders.JsonCacheFile(tmp_path / "orders_cache.json", indent=2)
    monkeypatch.setattr(ebay_orders, "_orders_cache_file", lambda: cache)
    monkeypatch.setattr(ebay_orders, "get_user_token", _fake_token)
    return cache


async def _fake_token() -> str:
    return "tok"


def test_pagination_fetches_remaining_pages_concurrently(_isolate_cache, monkeypatch):
    """Page 1 is awaited to learn total; the remaining pages run concurrently."""
    total = 900  # → offsets 0,200,400,600,800 = 5 pages (4 after the first)
    page_offsets: list[int] = []
    overlap = {"max_in_flight": 0, "in_flight": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        limit = int(request.url.params["limit"])
        page_offsets.append(offset)
        overlap["in_flight"] += 1
        overlap["max_in_flight"] = max(overlap["max_in_flight"], overlap["in_flight"])
        await asyncio.sleep(0.05)  # widen the window so concurrency is observable
        overlap["in_flight"] -= 1
        orders = [_order(str(i)) for i in range(offset, min(offset + limit, total))]
        return httpx.Response(200, json={"orders": orders, "total": total})

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: orig_client(transport=transport))

    orders, from_cache = asyncio.run(ebay_orders.fetch_recent_orders(days=30, force=True))

    assert from_cache is False
    assert len(orders) == total
    assert sorted(page_offsets) == [0, 200, 400, 600, 800]  # every page, no gaps/extras
    assert page_offsets[0] == 0  # page 1 fetched first (to learn total)
    # The 4 remaining pages are gathered, not walked sequentially.
    assert overlap["max_in_flight"] >= 2


def test_single_page_when_under_limit(_isolate_cache, monkeypatch):
    requests: list[int] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        requests.append(offset)
        return httpx.Response(200, json={"orders": [_order("1")], "total": 1})

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: orig_client(transport=transport))

    orders, _ = asyncio.run(ebay_orders.fetch_recent_orders(days=30, force=True))

    assert len(orders) == 1
    assert requests == [0]  # no needless second request when total <= limit


def test_peek_serves_stale_cache(_isolate_cache):
    cache = _isolate_cache
    # Fresh entry
    cache.save({"fetched_at": time.time(), "orders": [_order("1")]})
    orders, is_fresh = ebay_orders.peek_orders_cache()
    assert is_fresh is True
    assert len(orders) == 1

    # Stale entry is still returned, flagged not-fresh (server-side SWR)
    cache.save({"fetched_at": time.time() - ebay_orders.ORDERS_CACHE_SECONDS - 60, "orders": [_order("2")]})
    orders, is_fresh = ebay_orders.peek_orders_cache()
    assert is_fresh is False
    assert len(orders) == 1

    # No cache file → (None, False)
    cache.delete()
    orders, is_fresh = ebay_orders.peek_orders_cache()
    assert orders is None
    assert is_fresh is False


def test_partial_refund_stays_ready_to_ship():
    """A shipping-only (partial) refund still owes the item, so it stays awaiting shipment."""
    order = _order("1")
    order["orderPaymentStatus"] = "PARTIALLY_REFUNDED"
    assert ebay_orders._parse_order(order)["status"] == "AWAITING_SHIPMENT"


def test_full_refund_is_not_ready_to_ship():
    """A full refund means nothing is owed; it must not show as awaiting shipment."""
    order = _order("1")
    order["orderPaymentStatus"] = "FULLY_REFUNDED"
    assert ebay_orders._parse_order(order)["status"] != "AWAITING_SHIPMENT"


def test_fresh_cache_short_circuits_fetch(_isolate_cache, monkeypatch):
    _isolate_cache.save({"fetched_at": time.time(), "orders": [_order("1")]})

    def _boom(*a, **k):
        raise AssertionError("should not hit the network when cache is fresh")

    monkeypatch.setattr(httpx, "AsyncClient", _boom)
    orders, from_cache = asyncio.run(ebay_orders.fetch_recent_orders(days=30, force=False))
    assert from_cache is True
    assert len(orders) == 1
