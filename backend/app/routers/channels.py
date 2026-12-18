"""Multi-marketplace ("Channels") endpoints.

A read surface over the unified cross-channel listing registry: where each
physical card is listed across marketplaces, plus the oversell-guard health
(conflicts) and an on-demand reconcile. The Pending cross-channel removals
(TCGplayer CSV-upload tasks) surface through the existing /api/moves feed.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter

from app.db import inventory_db

router = APIRouter(prefix="/api/channels", tags=["channels"])
logger = logging.getLogger(__name__)


@router.get("/registry")
def registry():
    """Unified listings grouped by physical card (storage_location).

    Each entry lists every marketplace the card is on with its per-channel
    status/price, so the UI can show "where is this card live" at a glance.
    """
    grouped: dict[str, dict] = {}
    for row in inventory_db.all_listings():
        loc = row["storage_location"]
        entry = grouped.setdefault(loc, {"storage_location": loc, "platforms": []})
        entry["platforms"].append(
            {
                "platform": row["platform"],
                "platform_listing_id": row["platform_listing_id"],
                "status": row["status"],
                "price": row["price"],
                "updated_at": row["updated_at"],
            }
        )
    cards = list(grouped.values())
    return {
        "cards": cards,
        "total": len(cards),
        "platforms": sorted({p["platform"] for c in cards for p in c["platforms"]}),
    }


@router.get("/conflicts")
def conflicts():
    """Cards sold on one channel but still listed on another (oversell alarms)."""
    found = inventory_db.find_oversell_conflicts()
    return {"conflicts": found, "total": len(found)}


@router.post("/audit/run")
async def run_audit():
    """Reconcile the registry from the per-platform tables and report conflicts."""
    from app.services.oversell_guard import run_oversell_audit

    found = await run_oversell_audit()
    return {"conflicts": found, "total": len(found)}
