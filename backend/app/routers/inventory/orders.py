"""Order endpoints: get-orders, mark-sold, ship."""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.services.ebay_auth import get_auth_status
from app.services.ebay_logistics import (
    LogisticsAccessError,
    check_logistics_access,
    create_label_for_orders,
)
from app.services.ebay_orders import mark_order_shipped, peek_orders_cache
from app.services.inventory_service import enrich_orders_with_locations
from app.services.order_sync import SyncResult

logger = logging.getLogger(__name__)
router = APIRouter()

# Background tasks kept referenced so the event loop doesn't GC them mid-flight.
_bg_tasks: set[asyncio.Task] = set()
_refresh_in_flight = False


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)


async def _post_sync(sync_result: SyncResult) -> None:
    """eBay quantity write-back + dashboard rebuild — kept off the request path.

    Reconciling eBay quantities (Trading ReviseItem, with an Inventory API
    fallback) is a write-back that doesn't change what the Orders tab renders,
    so it must never block the response.
    """
    from app.services.order_sync import reconcile_sold_quantities
    from app.services.portfolio_analytics import rebuild_dashboard_async

    try:
        # Close the revise/sync race: bring eBay quantity down to local stock
        # for any listing that just sold a copy, so eBay stops over-advertising.
        revised = await reconcile_sold_quantities(sync_result.sold_item_ids)
        if revised:
            logger.info("Reconciled %d eBay listing quantities post-sale", revised)
    except Exception:
        logger.exception("Post-sale eBay reconcile failed")

    try:
        # Cross-channel oversell guard: a card that sold on eBay must come down
        # on every OTHER marketplace still listing the same physical copy.
        from app.services.oversell_guard import fan_out_takedowns

        takedowns = await fan_out_takedowns("ebay", sync_result.sold_storage_locations)
        if takedowns:
            logger.info("Oversell guard: %d cross-channel takedowns after eBay sales", len(takedowns))
    except Exception:
        logger.exception("Post-sale cross-channel oversell guard failed")

    # New sales change the Performance dashboard — recompute it in the
    # background. When this sync found nothing new, fall back to daily staleness.
    if sync_result.auto_sold or sync_result.reverted:
        rebuild_dashboard_async()
    else:
        rebuild_dashboard_async(max_age_hours=24)


async def _fetch_and_sync(days: int, force: bool) -> tuple[list[dict], SyncResult]:
    """Fetch fresh orders, sync inventory locally, schedule the eBay write-back."""
    from app.services.order_sync import fetch_orders_and_sync

    # reconcile_ebay=False: the eBay quantity write-back is scheduled below
    # instead, so rendering the Orders tab never waits on it. Every *other*
    # caller of fetch_orders_and_sync gets the write-back inline.
    orders, sync_result, from_cache = await fetch_orders_and_sync(days, force=force, reconcile_ebay=False)
    if not from_cache:
        _spawn(_post_sync(sync_result))
    return orders, sync_result


async def _background_refresh(days: int) -> None:
    global _refresh_in_flight
    try:
        await _fetch_and_sync(days, force=True)
    except Exception:
        logger.exception("Background orders refresh failed")
    finally:
        _refresh_in_flight = False


def _schedule_refresh(days: int) -> None:
    """Revalidate stale orders in the background, single-flight (no stampede)."""
    global _refresh_in_flight
    if _refresh_in_flight:
        return
    _refresh_in_flight = True
    _spawn(_background_refresh(days))


def _orders_payload(orders: list[dict], sync_result: SyncResult, *, stale: bool) -> dict:
    return {
        "orders": orders,
        "total": len(orders),
        "stale": stale,
        "sync": {
            "auto_sold": sync_result.auto_sold,
            "reverted": sync_result.reverted,
            "skipped": sync_result.skipped,
            "warnings": sync_result.warnings,
        },
    }


@router.get("/orders")
async def get_orders(
    days: int = Query(30, ge=1, le=90),
    force: bool = Query(False, description="Bypass cache"),
):
    """Fetch recent eBay orders, auto-sync inventory, and enrich with storage locations.

    Serves cached orders instantly; stale data is revalidated in the background
    so opening the tab never blocks on a full eBay fetch + sync.
    """
    # Serve whatever's cached right away; revalidate in the background if stale.
    if not force:
        cached, is_fresh = peek_orders_cache()
        if cached is not None:
            await asyncio.to_thread(enrich_orders_with_locations, cached)
            if not is_fresh:
                _schedule_refresh(days)
            return _orders_payload(cached, SyncResult(), stale=not is_fresh)

    if not get_auth_status().get("connected"):
        return _orders_payload([], SyncResult(), stale=False)

    # Cold start (no cache) or explicit refresh: fetch now (parallelized, fast).
    try:
        orders, sync_result = await _fetch_and_sync(days, force=force)
    except RuntimeError as e:
        raise HTTPException(502, str(e))

    await asyncio.to_thread(enrich_orders_with_locations, orders)
    return _orders_payload(orders, sync_result, stale=False)


class MarkSoldRequest(BaseModel):
    inventory_id: int
    order_id: str = ""


@router.post("/orders/mark-sold")
async def mark_order_sold(body: MarkSoldRequest):
    """Mark an inventory location as sold for an order (manual override)."""
    from app.db.inventory_db import mark_sold

    await asyncio.to_thread(mark_sold, body.inventory_id, body.order_id)
    return {"status": "ok"}


class ShipOrderRequest(BaseModel):
    tracking_number: str = ""
    carrier: str = "USPS"


@router.post("/orders/{order_id}/ship")
async def ship_order(order_id: str, body: ShipOrderRequest):
    """Mark an order as shipped on eBay with optional tracking info."""
    try:
        result = await mark_order_shipped(
            order_id,
            tracking_number=body.tracking_number,
            carrier=body.carrier,
        )
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    return result


@router.get("/orders/label-access")
async def orders_label_access():
    """Report whether in-app shipping labels (eBay Logistics) are available.

    The Logistics API is a white-list-only Limited Release, so this is a
    best-effort probe. Returns ``{available, reason}`` and never errors for the
    not-approved case (the UI hides/greys the buy-label action on ``False``).
    """
    available, reason = await check_logistics_access()
    return {"available": available, "reason": reason}


class BuyLabelRequest(BaseModel):
    order_ids: list[str]


@router.post("/orders/label")
async def buy_order_label(body: BuyLabelRequest):
    """Buy one shipping label for one order — or one combined label for several
    same-buyer orders — then mark each constituent order shipped with the
    returned tracking.

    Returns ``{tracking_number, carrier, label_pdf_base64, label_url}``. When
    Logistics access is missing, returns HTTP 409 with
    ``{detail, reason: "logistics_access_required"}`` instead of a generic error.
    """
    if not body.order_ids:
        raise HTTPException(400, "order_ids must not be empty")

    try:
        result = await create_label_for_orders(body.order_ids)
    except LogisticsAccessError as e:
        return JSONResponse(status_code=409, content={"detail": e.detail, "reason": e.reason})
    except ValueError as e:
        # Local precondition failure (unsynced order, not connected to eBay).
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        # Genuine eBay-upstream failure (quote/shipment call failed, no rates).
        raise HTTPException(502, str(e))

    # The label is bought — money spent — so recording the shipment must never
    # fail the response. Mark each order shipped with the shared tracking; on a
    # per-order failure, log and still return the label to the caller.
    tracking = result.get("tracking_number", "")
    carrier = result.get("carrier", "") or "USPS"
    for order_id in body.order_ids:
        try:
            await mark_order_shipped(order_id, tracking_number=tracking, carrier=carrier)
        except Exception:
            logger.exception("Label bought but marking order %s shipped failed", order_id)

    label_pdf = result.get("label_pdf_base64")
    if label_pdf:
        from app.services.label_printer import store_label_pdf

        try:
            await asyncio.to_thread(store_label_pdf, base64.b64decode(label_pdf))
        except (binascii.Error, ValueError, OSError):
            logger.exception("Could not save the bought label for reprints")

    return result


class LabelJobsRequest(BaseModel):
    label_pdf_base64: str


class OrderLabelJobRequest(BaseModel):
    ship_to_name: str
    ship_to_postal_code: str
    label_pdf_base64: str | None = None


def _decode_label(label_base64: str) -> bytes:
    try:
        return base64.b64decode(label_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "label_pdf_base64 is not valid base64")


@router.post("/orders/label-jobs")
async def orders_label_jobs(body: LabelJobsRequest):
    from app.services.label_printer import PrinterError, label_jobs

    data = _decode_label(body.label_pdf_base64)
    try:
        jobs = await asyncio.to_thread(label_jobs, data)
    except PrinterError as e:
        raise HTTPException(422, str(e))
    return {"jobs": [base64.b64encode(job).decode() for job in jobs]}


@router.post("/orders/order-label-job")
async def orders_order_label_job(body: OrderLabelJobRequest):
    from app.services.label_printer import LabelNotFound, PrinterError, order_label_job, store_label_pdf

    if body.label_pdf_base64:
        data = _decode_label(body.label_pdf_base64)
        if not data.startswith(b"%PDF"):
            raise HTTPException(400, "That file is not a PDF.")
        await asyncio.to_thread(store_label_pdf, data)
    try:
        job, page = await asyncio.to_thread(order_label_job, body.ship_to_name, body.ship_to_postal_code)
    except LabelNotFound as e:
        raise HTTPException(404, str(e))
    except PrinterError as e:
        raise HTTPException(422, str(e))
    return {"job": base64.b64encode(job).decode(), "page": page}
