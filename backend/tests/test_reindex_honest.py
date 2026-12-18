"""Soft reindex must report honestly: inventory-managed listings can't be
soft-reindexed (no DispatchTimeMax crawl trigger), so they're 'skipped' rather
than counted as a fake success."""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import listing_channel
from app.services.listing_health import reindex_listings


def _patches(revise):
    return (
        patch("app.services.listing_health.repair.revise_listing", revise),
        patch("app.services.listing_health.repair.metrics_db.record_actions"),
    )


class TestReindexHonest:
    async def test_known_inventory_listing_is_skipped_without_calling_ebay(self, inventory_db_path):
        listing_channel.set_channel("inv1", listing_channel.INVENTORY)
        revise = AsyncMock()
        p = _patches(revise)
        with p[0], p[1]:
            result = await reindex_listings(["inv1"])
        assert result["skipped"] == 1
        assert result["reindexed"] == 0
        assert revise.await_count == 0  # never burned an API call on a doomed nudge

    async def test_noop_fallback_counts_as_skipped(self, inventory_db_path):
        # Unknown channel -> revise tried, fell back to an inventory no-op (changed=False).
        revise = AsyncMock(return_value={"item_id": "u1", "status": "revised", "changed": False})
        p = _patches(revise)
        with p[0], p[1]:
            result = await reindex_listings(["u1"])
        assert result["skipped"] == 1
        assert result["reindexed"] == 0

    async def test_real_trading_revise_counts_as_reindexed(self, inventory_db_path):
        revise = AsyncMock(return_value={"item_id": "t1", "status": "revised", "changed": True})
        p = _patches(revise)
        with p[0], p[1]:
            result = await reindex_listings(["t1"])
        assert result["reindexed"] == 1
        assert result["skipped"] == 0

    async def test_error_counts_as_error(self, inventory_db_path):
        revise = AsyncMock(return_value={"item_id": "e1", "status": "error", "error": "boom"})
        p = _patches(revise)
        with p[0], p[1]:
            result = await reindex_listings(["e1"])
        assert result["errors"] == 1
        assert result["reindexed"] == 0
        assert result["skipped"] == 0
