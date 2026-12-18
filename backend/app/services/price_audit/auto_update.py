"""Daily auto-apply of price-audit gaps: raise underpriced, lower overpriced.

Same gated-ticker pattern as :mod:`app.services.ebay_listing_refresher`: a
default-off ``auto_update_enabled`` flag in the settings KV table gates all
real work, a 24h min interval paces the daily run, and the run summary is
persisted under ``price_audit_auto_last_run`` for the UI.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta

from app.services.price_audit.audit import run_price_audit
from app.services.price_audit.store import remove_items_from_cache

logger = logging.getLogger(__name__)

SETTINGS_KEY = "price_audit_auto_settings"
_LAST_RUN_KEY = "price_audit_auto_last_run"
_MIN_RUN_INTERVAL_HOURS = 24

# Cap the planned-item list persisted/returned for previews so a huge audit
# doesn't bloat the settings KV row or the run-now response.
_MAX_PREVIEW_ITEMS = 200

# Single-flight guard: at most one price-audit scan runs at a time, shared
# between the manual UI scan endpoint and the daily auto-update job. Safe under
# the single-worker event loop: the check-and-set has no await, so coroutines
# can't interleave.
_scan_inflight: asyncio.Task | None = None


async def run_price_audit_singleflight(force_enrich: bool = False, skip_graded: bool = False) -> dict:
    """Run (or join) the single in-flight price-audit scan.

    Callers with different options join whatever scan is already running rather
    than stacking a second one; a full manual scan result is a superset of a
    graded-skipping one, and the reverse collision (manual joins the auto job's
    scan) is a rare, self-correcting inconvenience.
    """
    global _scan_inflight
    if _scan_inflight is None or _scan_inflight.done():
        _scan_inflight = asyncio.ensure_future(
            asyncio.to_thread(run_price_audit, force_enrich=force_enrich, skip_graded=skip_graded)
        )
    return await _scan_inflight


async def apply_price_updates(updates: list[dict]) -> dict:
    """Batch-revise eBay listing prices. Each update: ``{item_id, price}``.

    Shared by the manual audit Update button and the daily auto-update job.
    Successful revisions are dropped from the cached audit so the UI stops
    showing them as flagged.
    """
    from app.services.ebay_trading_api import revise_listing

    sem = asyncio.Semaphore(5)

    async def _revise_one(u: dict) -> dict:
        async with sem:
            try:
                result = await revise_listing(u["item_id"], price=u["price"])
                if result.get("status") == "revised":
                    return {"item_id": u["item_id"], "status": "updated"}
                return {"item_id": u["item_id"], "status": "error", "error": result.get("error", "Unknown")}
            except RuntimeError as e:
                return {"item_id": u["item_id"], "status": "error", "error": str(e)}

    results = await asyncio.gather(*[_revise_one(u) for u in updates])

    updated = sum(1 for r in results if r["status"] == "updated")
    errors = sum(1 for r in results if r["status"] == "error")
    success_ids = {r["item_id"] for r in results if r["status"] == "updated"}
    if success_ids:
        await asyncio.to_thread(remove_items_from_cache, success_ids)

    return {"total": len(updates), "updated": updated, "errors": errors, "results": list(results)}


def select_auto_updates(items: list[dict], settings: dict) -> list[dict]:
    """Pick the audit rows the auto-updater should push.

    Mirrors the UI's change-magnitude filter (usePriceAudit): the move
    ``|target - ebay|`` — in $ or, for unit "%", as a percentage of the current
    eBay price — must fall within [min_change, max_change]; unset bounds are
    open. Direction toggles gate raises vs cuts independently.
    """
    directions: set[str] = set()
    if settings.get("update_underpriced", True):
        directions.add("underpriced")
    if settings.get("update_overpriced", True):
        directions.add("overpriced")

    unit = settings.get("change_unit", "$")
    min_change = settings.get("min_change")
    max_change = settings.get("max_change")

    selected: list[dict] = []
    for item in items:
        if item.get("direction") not in directions:
            continue
        # Graded slabs are never auto-repriced: their anchor (eBay active floor)
        # is too noisy to push unattended, even when a cached comp exists.
        if item.get("is_graded"):
            continue
        if item.get("target_price") is None or item.get("difference") is None:
            continue
        abs_diff = abs(item["difference"])
        if unit == "%":
            ebay_price = item.get("ebay_price") or 0
            magnitude = (abs_diff / ebay_price * 100) if ebay_price > 0 else 0.0
        else:
            magnitude = abs_diff
        if min_change is not None and magnitude < min_change:
            continue
        if max_change is not None and magnitude > max_change:
            continue
        selected.append(item)
    return selected


def _planned_item(item: dict) -> dict:
    return {
        "item_id": item.get("item_id", ""),
        "title": item.get("title", ""),
        "ebay_price": item.get("ebay_price"),
        "target_price": item.get("target_price"),
        "difference": item.get("difference"),
        "direction": item.get("direction"),
    }


async def run_auto_price_update(settings: dict, dry_run: bool = False) -> dict:
    """Scan, select per settings, and (unless dry_run) push target prices.

    Refreshes TCG market prices like a normal scan (fresh anchors are the point
    of a daily run) but never fetches eBay graded comps — and graded slabs are
    excluded from the selection outright, so the job only ever touches raw
    cards.

    A dry run only answers "what would the filters select right now?", so it
    reuses the cached audit instead of paying for a fresh multi-minute scan;
    it only scans when no cached audit exists at all.
    """
    audit: dict | None = None
    if dry_run:
        from app.services.price_audit.store import load_cached_audit

        audit = await asyncio.to_thread(load_cached_audit)
    if audit is None:
        audit = await run_price_audit_singleflight(skip_graded=True)
    items = audit.get("items", [])
    candidates = sum(1 for i in items if i.get("direction") in ("underpriced", "overpriced"))
    selected = select_auto_updates(items, settings)
    net_change = round(sum((i.get("target_price") or 0) - (i.get("ebay_price") or 0) for i in selected), 2)

    summary = {
        "dry_run": dry_run,
        "checked": audit.get("total_checked", 0),
        "underpriced": audit.get("total_underpriced", 0),
        "overpriced": audit.get("total_overpriced", 0),
        "planned": len(selected),
        "skipped_by_filter": candidates - len(selected),
        "net_change": net_change,
        "items": [_planned_item(i) for i in selected[:_MAX_PREVIEW_ITEMS]],
    }
    if dry_run:
        return summary

    result = await apply_price_updates([{"item_id": i["item_id"], "price": i["target_price"]} for i in selected])
    return {**summary, "updated": result["updated"], "errors": result["errors"], "results": result["results"]}


async def record_run_summary(result: dict) -> dict:
    """Persist a compact last-run summary (no item list) for the status UI."""
    from app.db.settings_db import save_setting

    summary = {
        "ran_at": datetime.now(UTC).isoformat(),
        "checked": result.get("checked", 0),
        "underpriced": result.get("underpriced", 0),
        "overpriced": result.get("overpriced", 0),
        "planned": result.get("planned", 0),
        "skipped_by_filter": result.get("skipped_by_filter", 0),
        "updated": result.get("updated", 0),
        "errors": result.get("errors", 0),
        "net_change": result.get("net_change", 0.0),
    }
    await asyncio.to_thread(save_setting, _LAST_RUN_KEY, json.dumps(summary))
    return summary


async def maybe_run_auto_price_update() -> dict | None:
    """Run the auto price update if enabled and it hasn't run in the last 24h.

    Returns the stored run summary, or ``None`` when skipped.
    """
    from app.db.settings_db import get_setting

    raw = await asyncio.to_thread(get_setting, SETTINGS_KEY)
    if not raw:
        return None
    try:
        settings = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not settings.get("auto_update_enabled"):
        return None

    last_raw = await asyncio.to_thread(get_setting, _LAST_RUN_KEY)
    if last_raw:
        try:
            ran_at = datetime.fromisoformat(json.loads(last_raw)["ran_at"])
            if (datetime.now(UTC) - ran_at) < timedelta(hours=_MIN_RUN_INTERVAL_HOURS):
                return None
        except (ValueError, TypeError, KeyError):
            pass

    logger.info("Auto price update: starting scheduled run")
    result = await run_auto_price_update(settings)
    summary = await record_run_summary(result)
    logger.info("Auto price update: %s", summary)
    return summary


async def auto_price_update_loop(check_interval_hours: float = 6.0) -> None:
    """Gated ticker that applies audited price gaps daily when enabled.

    Mirrors :func:`ebay_listing_refresher.auto_refresh_loop`. The default-off
    ``auto_update_enabled`` flag gates all real work, so this is a no-op until
    the user opts in. No scheduler lib — just a ticker on the app event loop.
    """
    await asyncio.sleep(150)  # boot settle before first check
    while True:
        try:
            await maybe_run_auto_price_update()
        except Exception:
            logger.exception("Auto price update tick failed")
        await asyncio.sleep(check_interval_hours * 3600)
