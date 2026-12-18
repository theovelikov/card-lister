"""A listing our sync lost must not render as a listing that has no price.

The inventory grid reads price from the eBay cache, and the seller-list fetch
drops live listings by the hundred. Item 206000000105 was live at $1.99 with two
copies and ~20 impressions a day while the UI showed "—", indistinguishable from
a broken listing. The last price the metrics sync saw is the honest fallback:
that sync enumerates listings through a different API, so it still holds a real
number for exactly the listings the cache is missing.
"""

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import inventory_service


def _enrich(listing, *, cache_items, metrics_price=None, active_ids=None):
    rows = [{"item_id": "ITEM", "price": metrics_price}] if metrics_price is not None else []

    class _Conn:
        def execute(self, sql, *args):
            class _R:
                def fetchall(_self):
                    if "listing_metrics_daily" in sql:
                        return rows
                    return []

            return _R()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    with (
        patch.object(inventory_service, "load_cache", return_value={"items": cache_items}),
        patch.object(inventory_service, "load_active_ids", return_value=active_ids),
        patch.object(inventory_service, "get_inventory_db", return_value=_Conn()),
        patch.object(inventory_service, "backfill_image_urls"),
        patch.object(inventory_service, "get_cards_connection") as cards,
    ):
        cards.return_value.execute.return_value.fetchall.return_value = []
        inventory_service.enrich_listings_with_cache([listing], include_scans=False)
    return listing


def test_uncached_but_active_shows_its_last_known_price():
    out = _enrich(
        {"ebay_item_id": "ITEM", "card_name": "Noctowl", "set_name": "PRE", "card_number": "78"},
        cache_items=[],
        metrics_price=1.99,
        active_ids={"ITEM"},
    )
    assert out["price"] == 1.99
    assert out["price_is_last_known"] is True
    assert out["sync_gap"] is True
    assert out["active"] is False


def test_uncached_and_gone_from_ebay_is_not_a_sync_gap():
    """Same missing-from-cache state, opposite meaning — the badge must not claim
    eBay vouches for a listing eBay does not list."""
    out = _enrich(
        {"ebay_item_id": "ITEM", "card_name": "X", "set_name": "Y", "card_number": "1"},
        cache_items=[],
        metrics_price=1.99,
        active_ids={"SOMETHING_ELSE"},
    )
    assert out["sync_gap"] is False


def test_unknown_oracle_never_claims_a_sync_gap():
    """``None`` means we could not ask eBay, which is not evidence of anything."""
    out = _enrich(
        {"ebay_item_id": "ITEM", "card_name": "X", "set_name": "Y", "card_number": "1"},
        cache_items=[],
        active_ids=None,
    )
    assert out["sync_gap"] is False
    assert out["price"] is None


def test_a_cached_listing_uses_the_cache_price():
    out = _enrich(
        {"ebay_item_id": "ITEM", "card_name": "X", "set_name": "Y", "card_number": "1"},
        cache_items=[{"item_id": "ITEM", "price": 4.99, "title": "T"}],
        metrics_price=1.99,
        active_ids={"ITEM"},
    )
    assert out["price"] == 4.99
    assert out["active"] is True
    assert "price_is_last_known" not in out
