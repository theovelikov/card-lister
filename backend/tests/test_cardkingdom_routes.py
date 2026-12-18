"""The Card Kingdom offer/sell endpoints, over the wire.

The services behind these are covered in depth by test_cardkingdom_offers and
test_cardkingdom_sell; what's checked here is the request/response contract the
frontend actually codes against.
"""

from unittest.mock import AsyncMock, patch

import pytest


@pytest.fixture
def routes():
    """Patch the service layer the export router imports."""
    with (
        patch("app.routers.export.run_cardkingdom_offer_scan") as scan,
        patch("app.routers.export.load_cached_offers") as cached,
        patch("app.routers.export.initiate_sell") as initiate,
        patch("app.routers.export.confirm_sell", new_callable=AsyncMock) as confirm,
        patch("app.routers.export.cancel_sell") as cancel,
        patch("app.routers.export.open_sell_orders") as open_orders,
    ):
        yield {
            "scan": scan,
            "cached": cached,
            "initiate": initiate,
            "confirm": confirm,
            "cancel": cancel,
            "open": open_orders,
        }


def test_scanning_passes_the_force_enrich_flag_through(app_client, routes):
    routes["scan"].return_value = {"total_scanned": 3, "items": []}

    response = app_client.post("/api/export/cardkingdom/offers/scan?force_enrich=true")

    assert response.status_code == 200
    assert response.json()["total_scanned"] == 3
    routes["scan"].assert_called_once_with(True)


def test_the_cached_scan_is_a_404_before_the_first_run(app_client, routes):
    routes["cached"].return_value = None

    assert app_client.get("/api/export/cardkingdom/offers/cached").status_code == 404


def test_staging_an_order_takes_storage_slots(app_client, routes):
    routes["initiate"].return_value = {"order": {"order_id": "abc"}, "accepted": [], "rejected": []}

    response = app_client.post(
        "/api/export/cardkingdom/sell/initiate", json={"storage_locations": ["MTG1-1-1", "MTG1-1-2"]}
    )

    assert response.status_code == 200
    routes["initiate"].assert_called_once_with(["MTG1-1-1", "MTG1-1-2"])


def test_an_empty_order_is_rejected_before_it_reaches_the_service(app_client, routes):
    assert app_client.post("/api/export/cardkingdom/sell/initiate", json={"storage_locations": []}).status_code == 400
    routes["initiate"].assert_not_called()


def test_a_service_refusal_surfaces_as_a_400_not_a_500(app_client, routes):
    from app.services.cardkingdom_sell import SellOrderError

    routes["initiate"].side_effect = SellOrderError("Card Kingdom isn't buying any of those cards right now.")

    response = app_client.post("/api/export/cardkingdom/sell/initiate", json={"storage_locations": ["MTG1-1-1"]})

    assert response.status_code == 400
    assert "isn't buying" in response.json()["detail"]


def test_confirming_forwards_the_accepted_subset(app_client, routes):
    routes["confirm"].return_value = {"order": {}, "ended": 1, "failed": [], "queue_removed": 1}

    response = app_client.post("/api/export/cardkingdom/sell/abc/confirm", json={"accepted_locations": ["MTG1-1-1"]})

    assert response.status_code == 200
    routes["confirm"].assert_awaited_once_with("abc", ["MTG1-1-1"])


def test_confirming_without_a_subset_confirms_the_whole_order(app_client, routes):
    routes["confirm"].return_value = {"order": {}, "ended": 2, "failed": [], "queue_removed": 2}

    app_client.post("/api/export/cardkingdom/sell/abc/confirm", json={})

    routes["confirm"].assert_awaited_once_with("abc", None)


def test_open_orders_are_listed_with_a_count(app_client, routes):
    routes["open"].return_value = [{"order_id": "abc"}]

    response = app_client.get("/api/export/cardkingdom/sell/open")

    assert response.json() == {"orders": [{"order_id": "abc"}], "count": 1}


def test_cancelling_reaches_the_service(app_client, routes):
    routes["cancel"].return_value = {"order": {"status": "cancelled"}}

    assert app_client.post("/api/export/cardkingdom/sell/abc/cancel").status_code == 200
    routes["cancel"].assert_called_once_with("abc")
