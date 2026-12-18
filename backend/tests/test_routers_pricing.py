"""Tests for app.routers.pricing (eBay + TCGPlayer pricing endpoints)."""

from __future__ import annotations

from dataclasses import dataclass
from unittest.mock import AsyncMock, patch

from tests.conftest import _make_ebay_listing

# ---------- Helper stubs ----------


@dataclass
class _StubPriceResult:
    q: str = "Pikachu Base Set"
    active_listings: int = 10
    active_low: float | None = 5.00
    active_median: float | None = 12.50
    active_high: float | None = 25.00
    sold_count: int = 5
    sold_low: float | None = 4.50
    sold_median: float | None = 11.00
    sold_avg: float | None = 12.00
    search_url: str = "https://www.ebay.com/sch/i.html?_nkw=Pikachu"
    sold_url: str = "https://www.ebay.com/sch/i.html?_nkw=Pikachu&LH_Sold=1"
    api_available: bool = True


@dataclass
class _StubListingsResult:
    listings: list
    api_available: bool = True
    search_url: str = "https://www.ebay.com/sch/i.html?_nkw=Pikachu"


# ---------- GET /api/pricing/ebay ----------


def test_ebay_prices_returns_result(app_client):
    stub = _StubPriceResult()

    with patch("app.routers.pricing.lookup_ebay_prices", new_callable=AsyncMock, return_value=stub):
        resp = app_client.get("/api/pricing/ebay", params={"q": "Pikachu Base Set"})

    assert resp.status_code == 200
    data = resp.json()
    assert data["q"] == "Pikachu Base Set"
    assert data["active_listings"] == 10
    assert data["active_low"] == 5.00
    assert data["active_median"] == 12.50
    assert data["active_high"] == 25.00
    assert data["sold_count"] == 5
    assert data["sold_median"] == 11.00
    assert data["api_available"] is True


# ---------- GET /api/pricing/ebay/listings ----------


def test_listings_sold(app_client):
    listing = _make_ebay_listing(sold_date="2025-01-15T00:00:00Z", price=10.00)
    stub = _StubListingsResult(listings=[listing])

    with patch("app.routers.pricing.search_ebay_listings", new_callable=AsyncMock, return_value=stub) as mock_fn:
        resp = app_client.get(
            "/api/pricing/ebay/listings",
            params={"q": "Pikachu", "sold": True, "limit": 5},
        )

    assert resp.status_code == 200
    mock_fn.assert_awaited_once_with("Pikachu", True, 5)
    data = resp.json()
    assert data["listings"][0]["sold_date"] == "2025-01-15T00:00:00Z"


# ---------- POST /api/pricing/tcgplayer/enrich ----------


def test_enrich_happy_path(app_client):
    prices_map = {
        "base1-25": {"market": 12.50, "low": 10.00},
        "base1-4": {"market": 350.00, "low": 300.00},
    }

    with patch("app.routers.pricing.enrich_cards", return_value=prices_map):
        resp = app_client.post(
            "/api/pricing/tcgplayer/enrich",
            json={"card_ids": ["base1-25", "base1-4"], "force": False},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["prices"]["base1-25"]["market"] == 12.50
    assert data["prices"]["base1-4"]["market"] == 350.00


def test_enrich_empty_ids_400(app_client):
    resp = app_client.post(
        "/api/pricing/tcgplayer/enrich",
        json={"card_ids": []},
    )
    assert resp.status_code == 400


def test_enrich_too_many_ids_400(app_client):
    resp = app_client.post(
        "/api/pricing/tcgplayer/enrich",
        json={"card_ids": [f"card-{i}" for i in range(501)]},
    )
    assert resp.status_code == 400


def test_enrich_service_error_502(app_client):
    with patch("app.routers.pricing.enrich_cards", side_effect=RuntimeError("TCGCSV down")):
        resp = app_client.post(
            "/api/pricing/tcgplayer/enrich",
            json={"card_ids": ["base1-25"]},
        )

    assert resp.status_code == 502
    assert "Failed" in resp.json()["detail"]


# ---------- POST /api/pricing/tcgplayer/refresh/{card_id} ----------


def test_refresh_card(app_client):
    price_data = {"market": 15.00, "low": 12.00}

    with patch("app.routers.pricing.refresh_card_price", return_value=price_data):
        resp = app_client.post("/api/pricing/tcgplayer/refresh/base1-25")

    assert resp.status_code == 200
    data = resp.json()
    assert data["card_id"] == "base1-25"
    assert data["price"]["market"] == 15.00


def test_refresh_error_502(app_client):
    with patch("app.routers.pricing.refresh_card_price", side_effect=RuntimeError("Boom")):
        resp = app_client.post("/api/pricing/tcgplayer/refresh/base1-25")

    assert resp.status_code == 502
    assert "Failed" in resp.json()["detail"]
