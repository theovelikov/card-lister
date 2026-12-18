"""Price audit endpoints: run, cached, update, auto-update job, hide/unhide."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.db.settings_db import get_setting, save_setting
from app.services.price_audit import load_cached_audit
from app.services.price_audit.auto_update import (
    SETTINGS_KEY,
    apply_price_updates,
    record_run_summary,
    run_auto_price_update,
    run_price_audit_singleflight,
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/price-audit")
async def price_audit_endpoint(
    force_enrich: bool = Query(False),
):
    """Compare eBay listing prices against TCG market prices.

    Scans are single-flight (shared with the daily auto-update job): concurrent
    callers join the in-progress run instead of launching a second full scan.
    """
    try:
        return await run_price_audit_singleflight(force_enrich=force_enrich)
    except RuntimeError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        # Surface the real reason instead of a bare 500 so the UI can show what
        # actually failed (TCG price refresh, eBay graded comps, DB, …).
        logger.exception("Price audit scan failed")
        raise HTTPException(status_code=500, detail=f"Price audit failed: {type(e).__name__}: {e}")


@router.get("/price-audit/cached")
async def price_audit_cached_endpoint():
    """Return the last cached price audit results without re-scanning."""
    cached = await asyncio.to_thread(load_cached_audit)
    if cached is None:
        raise HTTPException(status_code=404, detail="No cached audit. Run a scan first.")
    return cached


class PriceAuditUpdateItem(BaseModel):
    item_id: str
    price: float


class PriceAuditUpdateRequest(BaseModel):
    updates: list[PriceAuditUpdateItem]


@router.post("/price-audit/update")
async def price_audit_update_endpoint(body: PriceAuditUpdateRequest):
    """Batch-update eBay listing prices from audit results."""
    if not body.updates:
        raise HTTPException(400, "No updates provided")

    return await apply_price_updates([u.model_dump() for u in body.updates])


# ---------------------------------------------------------------------------
# Price Audit – Automatic daily update job
# ---------------------------------------------------------------------------


class PriceAuditAutoSettings(BaseModel):
    auto_update_enabled: bool = False
    update_underpriced: bool = True
    update_overpriced: bool = True
    # Change-magnitude window, mirroring the UI filter: only apply moves whose
    # |target - ebay| (in $ or % of the eBay price) is within [min, max].
    change_unit: Literal["$", "%"] = "$"
    min_change: float | None = None
    max_change: float | None = None


def _load_auto_settings() -> dict:
    settings_dict = PriceAuditAutoSettings().model_dump()
    raw = get_setting(SETTINGS_KEY)
    if raw:
        with contextlib.suppress(ValueError, TypeError):
            settings_dict = {**settings_dict, **json.loads(raw)}
    return settings_dict


@router.get("/price-audit/auto-settings")
async def get_price_audit_auto_settings():
    """Load auto price update settings."""
    return {"settings": await asyncio.to_thread(_load_auto_settings)}


@router.put("/price-audit/auto-settings")
async def save_price_audit_auto_settings(body: PriceAuditAutoSettings):
    """Persist auto price update settings."""
    await asyncio.to_thread(save_setting, SETTINGS_KEY, json.dumps(body.model_dump()))
    return {"status": "saved"}


@router.get("/price-audit/auto-status")
async def get_price_audit_auto_status():
    """Return the last auto price update run summary (counts + timestamp)."""
    raw = await asyncio.to_thread(get_setting, "price_audit_auto_last_run")
    if raw:
        try:
            return {"last_run": json.loads(raw)}
        except (ValueError, TypeError):
            pass
    return {"last_run": None}


@router.post("/price-audit/auto/run-now")
async def run_price_audit_auto_now(dry_run: bool = Query(False)):
    """Run the auto price update now (manual trigger).

    ``dry_run=true`` returns the planned updates without touching eBay — use it
    to preview before enabling the automatic daily job.
    """
    settings_dict = await asyncio.to_thread(_load_auto_settings)
    try:
        result = await run_auto_price_update(settings_dict, dry_run=dry_run)
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    if not dry_run:
        # Stamp the last run so the status UI updates and the daily ticker
        # doesn't immediately repeat a manual run.
        await record_run_summary(result)
    return result


# ---------------------------------------------------------------------------
# Price Audit – Hide / Unhide
# ---------------------------------------------------------------------------


class HideAuditItem(BaseModel):
    item_id: str
    title: str = ""


class HideAuditItemsRequest(BaseModel):
    items: list[HideAuditItem]


class UnhideAuditItemsRequest(BaseModel):
    item_ids: list[str]


@router.post("/price-audit/hide")
async def hide_audit_items_endpoint(body: HideAuditItemsRequest):
    """Hide items from price audit results."""
    from app.services.price_audit import hide_audit_items

    count = await asyncio.to_thread(hide_audit_items, [item.model_dump() for item in body.items])
    return {"hidden": count}


@router.post("/price-audit/unhide")
async def unhide_audit_items_endpoint(body: UnhideAuditItemsRequest):
    """Unhide previously hidden items."""
    from app.services.price_audit import unhide_audit_items

    count = await asyncio.to_thread(unhide_audit_items, body.item_ids)
    return {"unhidden": count}


@router.get("/price-audit/hidden")
async def get_hidden_audit_items_endpoint():
    """Return all currently hidden audit items."""
    from app.services.price_audit import get_hidden_audit_items

    items = await asyncio.to_thread(get_hidden_audit_items)
    return {"items": items, "total": len(items)}
