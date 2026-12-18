"""Needs-Attention rows carry the refresh disposition.

The frontend decides Re-index vs Relist vs "can't refresh" from these fields, so
_extract_diagnoses must pass through inventory_managed / relist_eligible /
relist_block_reason from the health audit.
"""

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import portfolio_analytics as pa


def _health_item(**over):
    item = {
        "item_id": "X",
        "diagnosis": "VISIBILITY_PROBLEM",
        "recommended_action": "reindex",
        "card_name": "Pikachu",
        "title": "Pikachu",
        "set_name": "Base",
        "image_url": None,
        "price": 5.0,
        "health_score": 80,
        "performance_score": 40,
        "perf_signals": {"impressions": 10, "views": 1, "ctr": 0.1, "conversion": 0.0, "watchers": 0},
        "age_days": 100,
        "missing_specifics": 0,
        "price_target": None,
        "inventory_managed": False,
        "relist_eligible": True,
        "relist_block_reason": None,
    }
    item.update(over)
    return item


def _extract(item):
    with patch.object(pa.metrics_db, "actioned_within", return_value=set()):
        return pa._extract_diagnoses({"items": [item]})


def test_disposition_passthrough_inventory_managed_dead_stock():
    out = _extract(_health_item(inventory_managed=True, relist_eligible=True, relist_block_reason=None))
    assert len(out) == 1
    assert out[0]["inventory_managed"] is True
    assert out[0]["relist_eligible"] is True
    assert out[0]["relist_block_reason"] is None


def test_disposition_passthrough_blocked():
    reason = "has sales — relisting would reset its history"
    out = _extract(_health_item(inventory_managed=True, relist_eligible=False, relist_block_reason=reason))
    assert out[0]["inventory_managed"] is True
    assert out[0]["relist_eligible"] is False
    assert out[0]["relist_block_reason"] == reason


def test_disposition_defaults_for_normal_listing():
    # A normal (Trading-managed) listing: not inventory-managed, relist not the path.
    out = _extract(_health_item())
    assert out[0]["inventory_managed"] is False
    assert out[0]["relist_eligible"] is True
