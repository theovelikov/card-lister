"""Wiring tests for the automatic re-indexer endpoints.

Covers settings round-trip (including the new tiered fields), the last-run
status endpoint, and the dry-run trigger. The dry run hits no eBay APIs: with
no inventory cache, ``get_stale_listings`` yields nothing, so the planner just
reports zero candidates.
"""

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class TestRefresherAutoEndpoints:
    def test_status_empty_before_any_run(self, app_client, inventory_db_path):
        resp = app_client.get("/api/inventory/refresher-status")
        assert resp.status_code == 200
        assert resp.json() == {"last_run": None}

    def test_settings_round_trip_with_tiered_fields(self, app_client, inventory_db_path):
        body = {
            "threshold_days": 90,
            "skip_with_sales": True,
            "auto_refresh_enabled": True,
            "skip_views_over": 40,
            "skip_watchers_over": 2,
            "reindex_threshold_days": 30,
            "refresh_threshold_days": 150,
            "cooldown_days": 21,
        }
        assert app_client.put("/api/inventory/refresher-settings", json=body).status_code == 200

        got = app_client.get("/api/inventory/refresher-settings").json()["settings"]
        assert got["auto_refresh_enabled"] is True
        assert got["reindex_threshold_days"] == 30
        assert got["refresh_threshold_days"] == 150
        assert got["cooldown_days"] == 21
        assert "daily_cap" not in got

    def test_dry_run_reports_zero_candidates_without_cache(self, app_client, inventory_db_path):
        # Patch the cache empty so the planner is deterministic and never reaches
        # eBay (a dry run wouldn't write, but this keeps the test hermetic).
        with patch("app.services.ebay_listing_refresher.load_cache", return_value={}):
            resp = app_client.post("/api/inventory/refresher/run-now?dry_run=true")
        assert resp.status_code == 200
        data = resp.json()
        assert data["dry_run"] is True
        assert data["candidates"] == 0
        assert data["soft"] == 0
        assert data["hard"] == 0
