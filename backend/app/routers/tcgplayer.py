"""TCGPlayer inventory management endpoints."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel

from app.db.tcgplayer_db import (
    add_pullsheet_upload,
    claim_pull_sheet_print,
    complete_fulfillment_run,
    complete_shipping_run,
    count_by_status,
    create_fulfillment_run,
    create_shipping_run,
    delete_locations,
    export_all,
    find_pullsheet_uploads_by_order_ids,
    get_active_fulfillment_run,
    get_all_locations,
    get_db,
    get_fulfillment_run,
    get_inventory_by_sku,
    get_latest_export_prices,
    get_latest_fulfillment_run,
    get_latest_removal_csv,
    get_location_sections,
    get_pullsheet_upload_result,
    get_pullsheet_uploads,
    get_shipping_run,
    get_tcgplayer_orders,
    mark_available,
    mark_removal_csv_submitted,
    mark_shipped_by_orders,
    mark_sold,
    reassign_finish,
    record_fulfillment_run_import,
    release_pull_sheet_print,
    save_removal_csv,
    total_count,
    update_fulfillment_run_status,
    update_shipping_run,
    upsert_pullsheet_orders,
)
from app.services import scan_preview_index
from app.services.dev_mode import require_dev_mode
from app.services.tcgplayer_churn import compute_section_stats
from app.services.tcgplayer_export import (
    find_sku_for_finish,
    generate_correction_csv,
    get_available_finishes_for_card,
)
from app.services.tcgplayer_inventory import (
    get_export_detail,
    get_exports,
)
from app.services.tcgplayer_pullsheet import parse_pullsheet, process_pullsheet
from app.services.tcgplayer_sku_merge import merge_sku_csv

router = APIRouter(prefix="/api/tcgplayer", tags=["tcgplayer"])
logger = logging.getLogger(__name__)


def _flag_scans(listings: list[dict]) -> None:
    """Mark which physical slots have an original scanned photo, joined by the
    SKU/storage-location convention (same index the eBay inventory list uses).
    Best-effort: a scan-index failure must never break the inventory list."""
    try:
        scan_index = scan_preview_index.get_index()
    except Exception:
        scan_index = {}
    for listing in listings:
        for loc in listing.get("locations", []):
            loc["has_scan"] = loc.get("storage_location") in scan_index


@router.get("/inventory")
def list_inventory(
    view: str = Query("by_sku", description="'by_sku' or 'flat'"),
    status: str | None = Query(None, description="Filter by status"),
    location_prefix: list[str] | None = Query(None, description="Filter by storage location prefix(es)"),
):
    """List TCGPlayer inventory — grouped by SKU or flat."""
    if view == "by_sku":
        listings = get_inventory_by_sku(location_prefixes=location_prefix)
        if status:
            listings = [l for l in listings if any(loc["status"] == status for loc in l["locations"])]
        _flag_scans(listings)
        return {"listings": listings, "total": len(listings)}
    locations = get_all_locations(status=status)
    return {"locations": locations, "total": len(locations)}


@router.get("/inventory/stats")
def inventory_stats():
    """TCGPlayer inventory statistics."""
    by_status = count_by_status()
    total = total_count()
    return {
        "total": total,
        "available": by_status.get("available", 0),
        "sold": by_status.get("sold", 0),
        "shipped": by_status.get("shipped", 0),
    }


@router.get("/inventory/sections")
def list_sections():
    """Return distinct storage location sections for filtering."""
    sections = get_location_sections()
    return {"sections": sections}


@router.get("/inventory/section-stats")
async def section_stats(threshold: float = Query(0.25, ge=0)):
    """Rank storage sections by churn eligibility (dump-worthiness).

    Runs off the event loop because the first call lazily loads the bundled
    SKU catalog CSVs (a few seconds) to join market prices.
    """
    return await asyncio.to_thread(compute_section_stats, threshold)


@router.get("/exports")
def list_exports():
    """List all TCGPlayer export records."""
    exports = get_exports()
    return {"exports": exports, "total": len(exports)}


@router.get("/exports/{export_id}/items")
def get_export_items_endpoint(export_id: int):
    """Get items for a specific export."""
    items = get_export_detail(export_id)
    return {"items": items, "total": len(items)}


@router.post("/sku-catalog/merge")
async def merge_sku_catalog(file: UploadFile = File(...)):
    """Merge a Seller Portal pricing export into the bundled SKU catalogs.

    Pushed by the Chrome extension's "Export & merge SKUs" flow (it captures
    the portal's own Export Filtered CSV). Rows route to the en/ja catalog by
    Product Line; existing SKUs update, new SKUs append; the in-process SKU
    cache is invalidated on change.
    """
    if not file.filename or not file.filename.endswith(".csv"):
        raise HTTPException(400, "File must be a CSV")

    content = await file.read()
    try:
        csv_text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        csv_text = content.decode("latin-1")

    try:
        # 220k-row catalog rewrite is seconds of blocking work — off the loop
        result = await asyncio.to_thread(merge_sku_csv, csv_text)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e

    return result


def _decode_csv(content: bytes) -> str:
    """Decode uploaded CSV bytes, tolerating a BOM and non-UTF-8 exports."""
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("latin-1")


async def _import_pullsheet_csv(csv_text: str, filename: str) -> dict:
    """Parse + import a pull-sheet CSV, record the upload, and fan out takedowns.

    Shared by the manual import endpoint and the fulfillment-run handshake so both
    paths have identical side effects. Returns the process_pullsheet summary.
    """
    parsed = parse_pullsheet(csv_text)
    if not parsed.items:
        raise HTTPException(400, "No items found in pull sheet")

    parsed_order_ids = sorted(
        {oid for oid in parsed.order_ids if oid}
        | {order.order_id for item in parsed.items for order in item.orders if order.order_id}
    )
    prior_uploads = await asyncio.to_thread(find_pullsheet_uploads_by_order_ids, parsed_order_ids)
    if prior_uploads:
        covered = {oid for upload in prior_uploads for oid in upload["overlap"]}
        if covered == set(parsed_order_ids) and len(prior_uploads) == 1 and prior_uploads[0].get("result_json"):
            import json

            prior_result = json.loads(prior_uploads[0]["result_json"])
            return {
                **prior_result,
                "duplicate": True,
                "already_imported_order_ids": parsed_order_ids,
                "original_upload_id": prior_uploads[0]["id"],
            }
        raise HTTPException(
            409,
            f"Pull sheet overlaps previously imported order(s): {', '.join(sorted(covered))}",
        )

    # Matching + marking-sold is synchronous DB work; run it off the event loop
    # so a big pull sheet doesn't block every other request.
    result = await asyncio.to_thread(process_pullsheet, parsed)

    all_order_ids = list({o["order_id"] for item in result["items"] for o in item["orders"]})
    card_count = sum(item["quantity"] for item in result["items"])

    import json

    upload_id = await asyncio.to_thread(
        add_pullsheet_upload,
        filename=filename or "unknown.csv",
        card_count=card_count,
        total_matched=result["total_matched"],
        total_unmatched=result["total_unmatched"],
        order_ids=all_order_ids,
        result_json=json.dumps(result),
    )
    order_counts: dict[str, int] = {}
    for item in result["items"]:
        for order in item["orders"]:
            order_counts[order["order_id"]] = order_counts.get(order["order_id"], 0) + order["qty"]
    await asyncio.to_thread(upsert_pullsheet_orders, upload_id, order_counts)

    # Cross-channel oversell guard: cards that just sold on TCGplayer must come
    # down on every other marketplace (e.g. eBay) still listing the same copy.
    try:
        from app.services.oversell_guard import fan_out_takedowns

        await fan_out_takedowns("tcgplayer", result.get("sold_storage_locations", []))
    except Exception:
        logger.exception("Cross-channel oversell guard after pull-sheet import failed")

    return result


@router.post("/import-pullsheet")
async def import_pullsheet(file: UploadFile = File(...)):
    """Import a TCGPlayer pull sheet CSV.

    Parses the pull sheet, matches items against local inventory,
    marks matched cards as sold, and returns storage locations.
    """
    if not file.filename or not file.filename.endswith(".csv"):
        raise HTTPException(400, "File must be a CSV")

    csv_text = _decode_csv(await file.read())
    return await _import_pullsheet_csv(csv_text, file.filename)


@router.get("/pullsheet-uploads")
def list_pullsheet_uploads():
    """List all pull sheet upload records."""
    uploads = get_pullsheet_uploads()
    return {"uploads": uploads, "total": len(uploads)}


@router.get("/pullsheet-uploads/{upload_id}/result")
def get_pullsheet_result(upload_id: int):
    """Get the full pull sheet result for reprinting."""
    result = get_pullsheet_upload_result(upload_id)
    if result is None:
        raise HTTPException(404, "Pull sheet result not found")
    return result


class MarkSoldRequest(BaseModel):
    inventory_id: int
    order_id: str = ""


@router.post("/orders/mark-sold")
def mark_order_sold(body: MarkSoldRequest):
    """Mark a TCGPlayer inventory location as sold."""
    mark_sold(body.inventory_id, body.order_id)
    return {"status": "ok"}


class MarkShippedRequest(BaseModel):
    order_ids: list[str]


@router.post("/orders/mark-shipped")
def mark_orders_shipped(body: MarkShippedRequest):
    """Mark all sold inventory for the given order IDs as shipped."""
    updated = mark_shipped_by_orders(body.order_ids)
    return {"status": "ok", "updated": updated}


@router.get("/orders")
def list_orders(status: str | None = Query(None)):
    orders = get_tcgplayer_orders(status)
    return {"orders": orders, "total": len(orders)}


@router.post("/shipping-run/arm", dependencies=[Depends(require_dev_mode)])
def arm_shipping_run(body: MarkShippedRequest):
    known = {order["order_id"] for order in get_tcgplayer_orders("pulled")}
    requested = sorted({oid.strip() for oid in body.order_ids if oid.strip()})
    unknown = [oid for oid in requested if oid not in known]
    if unknown:
        raise HTTPException(409, f"Orders are not awaiting shipment: {', '.join(unknown)}")
    try:
        run_id = create_shipping_run(requested)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"run_id": run_id, "order_ids": requested}


@router.get("/shipping-run/active", dependencies=[Depends(require_dev_mode)])
def active_shipping_run():
    run = get_shipping_run()
    return {"armed": bool(run), **(run or {})}


@router.post("/shipping-run/{run_id}/running", dependencies=[Depends(require_dev_mode)])
def shipping_run_running(run_id: str):
    if not update_shipping_run(run_id, "running"):
        raise HTTPException(404, "Shipping run not found")
    return {"status": "running"}


class ShippingRunCompleteRequest(BaseModel):
    error: str | None = None
    # Orders the extension could not locate on the portal's Ready-to-Ship page.
    # It never clicked Mark as Shipped for these, so they stay awaiting shipment.
    unconfirmed: list[str] | None = None


@router.post("/shipping-run/{run_id}/complete", dependencies=[Depends(require_dev_mode)])
def shipping_run_complete(run_id: str, body: ShippingRunCompleteRequest | None = None):
    if body and body.error:
        if not update_shipping_run(run_id, "error", body.error):
            raise HTTPException(404, "Shipping run not found")
        return {"status": "error"}
    updated = complete_shipping_run(run_id, body.unconfirmed if body else None)
    if updated < 0:
        raise HTTPException(404, "Shipping run not found")
    return {"status": "done", "updated": updated}


@router.get("/shipping-run/{run_id}", dependencies=[Depends(require_dev_mode)])
def shipping_run_status(run_id: str):
    run = get_shipping_run(run_id)
    if not run:
        raise HTTPException(404, "Shipping run not found")
    return run


@router.get("/inventory/available-finishes")
def available_finishes(
    set_name: str = Query(...),
    card_number: str = Query(...),
    condition: str = Query("NM"),
):
    """Return valid finish options from the SKU catalog for a card."""
    finishes = get_available_finishes_for_card(set_name, card_number, condition)
    return {"finishes": finishes}


class ReassignFinishRequest(BaseModel):
    location_ids: list[int]
    new_finish: str


@router.post("/inventory/reassign-finish")
def reassign_finish_endpoint(body: ReassignFinishRequest):
    """Change the finish (and SKU) for selected inventory locations."""
    with get_db() as conn:
        placeholders = ",".join("?" for _ in body.location_ids)
        rows = conn.execute(
            f"SELECT * FROM tcgplayer_inventory WHERE id IN ({placeholders}) AND status = 'available'",
            body.location_ids,
        ).fetchall()

    if not rows:
        raise HTTPException(404, "No available inventory found for the given IDs")

    old_sku_groups: dict[str, list[dict]] = {}
    for row in rows:
        r = dict(row)
        old_sku_groups.setdefault(r["tcgplayer_sku_id"], []).append(r)

    corrections = []
    total_updated = 0
    skipped_same = 0
    for old_sku_id, group_rows in old_sku_groups.items():
        sample = group_rows[0]

        if sample["finish"] == body.new_finish:
            skipped_same += len(group_rows)
            continue

        new_sku_id = find_sku_for_finish(
            sample["set_name"],
            sample["card_number"],
            sample["condition"],
            body.new_finish,
        )
        if not new_sku_id:
            raise HTTPException(
                404,
                f"No SKU found for {sample['card_name']} #{sample['card_number']} "
                f"({sample['set_name']}) with finish '{body.new_finish}'",
            )

        group_ids = [r["id"] for r in group_rows]
        total_updated += reassign_finish(group_ids, body.new_finish, new_sku_id)
        corrections.append(
            {
                "old_sku_id": old_sku_id,
                "new_sku_id": new_sku_id,
                "quantity": len(group_rows),
            }
        )

    csv_content = generate_correction_csv(corrections, listing_prices=get_latest_export_prices())
    return {
        "status": "ok",
        "updated": total_updated,
        "skipped_same_finish": skipped_same,
        "corrections": corrections,
        "correction_csv": csv_content,
    }


class MarkAvailableRequest(BaseModel):
    inventory_ids: list[int]


@router.post("/orders/mark-available")
def mark_order_available(body: MarkAvailableRequest):
    """Revert sold/shipped inventory locations back to available."""
    for inv_id in body.inventory_ids:
        mark_available(inv_id)
    return {"status": "ok", "updated": len(body.inventory_ids)}


class BulkRemoveRequest(BaseModel):
    location_ids: list[int]


@router.post("/inventory/bulk-remove")
def bulk_remove(body: BulkRemoveRequest):
    """Remove selected inventory locations and generate a removal CSV."""
    with get_db() as conn:
        placeholders = ",".join("?" for _ in body.location_ids)
        rows = conn.execute(
            f"SELECT * FROM tcgplayer_inventory WHERE id IN ({placeholders}) AND status = 'available'",
            body.location_ids,
        ).fetchall()

    if not rows:
        raise HTTPException(404, "No available inventory found for the given IDs")

    sku_counts: dict[str, int] = {}
    for row in rows:
        sku_id = row["tcgplayer_sku_id"]
        sku_counts[sku_id] = sku_counts.get(sku_id, 0) + 1

    deleted = delete_locations(body.location_ids)

    corrections = [{"old_sku_id": sku_id, "quantity": qty} for sku_id, qty in sku_counts.items()]
    csv_content = generate_correction_csv(corrections, listing_prices=get_latest_export_prices())
    save_removal_csv(csv_content, label=f"Removed {deleted} cards ({len(sku_counts)} SKUs)")

    return {
        "status": "ok",
        "deleted": deleted,
        "removal_csv": csv_content,
    }


@router.get("/removal-csv/latest")
def latest_removal_csv():
    """Most recent unsubmitted removal CSV, for the extension's localhost bridge."""
    record = get_latest_removal_csv()
    if record is None:
        raise HTTPException(404, "No pending removal CSV")
    return {
        "id": record["id"],
        "csv": record["csv_content"],
        "label": record["label"],
        "created_at": record["created_at"],
    }


@router.post("/removal-csv/{csv_id}/submitted")
def confirm_removal_csv_submitted(csv_id: int):
    """Handshake from the extension: the Seller Portal confirmed this removal
    was submitted (user clicked Move To Live and the portal reported success)."""
    if not mark_removal_csv_submitted(csv_id):
        raise HTTPException(404, "Removal CSV not found or already confirmed")
    return {"status": "ok", "id": csv_id}


# ---------------------------------------------------------------------------
# One-button order fulfillment handshake
# ---------------------------------------------------------------------------
#
# The app arms a run; the extension (on the Seller Portal Orders page) polls
# /fulfillment-run/active, downloads the pull sheet, posts the captured CSV back
# to /fulfillment-run/{id}/pullsheet (imported exactly like /import-pullsheet),
# triggers packing-slip printing, then marks the run done via /complete.


def _serialize_run(run: dict) -> dict:
    """Shape a fulfillment-run DB row into the polling response the app expects."""
    import json

    result = None
    if run.get("result_json"):
        try:
            result = json.loads(run["result_json"])
        except (TypeError, json.JSONDecodeError):
            result = None
    return {
        "run_id": run["run_id"],
        "status": run["status"],
        "orders_count": run["orders_count"] or 0,
        "imported_count": run["imported_count"] or 0,
        "slips_printed": bool(run["slips_printed"]),
        "pull_sheet_printed": bool(run["pull_sheet_printed"]),
        "error": run["error"],
        "updated_at": run["updated_at"],
        "result": result,
    }


@router.post("/fulfillment-run/arm")
def arm_fulfillment_run():
    """Arm a fulfillment run for the extension to pick up.

    Any in-flight run (armed/running/imported) is superseded so only the newest
    armed run is actionable.
    """
    run_id = create_fulfillment_run()
    return {"run_id": run_id}


@router.get("/fulfillment-run/active")
def active_fulfillment_run():
    """The most recent actionable (armed/running) run for the extension to poll."""
    run = get_active_fulfillment_run()
    if run is None:
        return {"armed": False, "run_id": None}
    return {"armed": True, "run_id": run["run_id"]}


@router.get("/fulfillment-run/latest")
def latest_fulfillment_run():
    """The most recent run of any status, for the app to reconcile on mount.

    Lets a freshly-loaded app recover a completed run whose pull sheet never
    printed because the tab that armed it was gone by the time it finished.
    """
    run = get_latest_fulfillment_run()
    return {"run": _serialize_run(run) if run else None}


@router.post("/fulfillment-run/{run_id}/pullsheet")
async def fulfillment_run_pullsheet(run_id: str, file: UploadFile = File(...)):
    """Import the pull-sheet CSV the extension captured for this run.

    Parses + imports exactly like /import-pullsheet, stores the summary on the
    run, sets status 'imported', and returns the import summary plus run_id.
    """
    run = get_fulfillment_run(run_id)
    if run is None:
        raise HTTPException(404, "Fulfillment run not found")
    if not file.filename or not file.filename.endswith(".csv"):
        raise HTTPException(400, "File must be a CSV")

    csv_text = _decode_csv(await file.read())
    try:
        result = await _import_pullsheet_csv(csv_text, file.filename)
    except HTTPException:
        # A bad/empty CSV is a transient extension issue — leave the run
        # actionable so it can retry rather than burning it on 'error'.
        raise
    except Exception as e:
        update_fulfillment_run_status(run_id, "error", str(e))
        raise

    import json

    orders_count = result.get("orders_processed", 0)
    imported_count = sum(item["quantity"] for item in result["items"])
    record_fulfillment_run_import(run_id, orders_count, imported_count, json.dumps(result))

    return {**result, "run_id": run_id}


class CompleteFulfillmentRunRequest(BaseModel):
    slips_printed: bool = False


@router.post("/fulfillment-run/{run_id}/complete")
def complete_fulfillment_run_endpoint(run_id: str, body: CompleteFulfillmentRunRequest | None = None):
    """Mark the run done (extension finished printing packing slips)."""
    slips_printed = body.slips_printed if body else False
    if not complete_fulfillment_run(run_id, slips_printed):
        raise HTTPException(404, "Fulfillment run not found")
    return {"ok": True}


class PrintSlipsRequest(BaseModel):
    pdf_base64: str


@router.post("/fulfillment-run/{run_id}/print-slips")
def fulfillment_run_print_slips(run_id: str, body: PrintSlipsRequest):
    if get_fulfillment_run(run_id) is None:
        raise HTTPException(404, "Fulfillment run not found")
    complete_fulfillment_run(run_id, False)
    return {"status": "not_printed"}


@router.post("/fulfillment-run/{run_id}/claim-pull-sheet-print")
def claim_pull_sheet_print_endpoint(run_id: str):
    """Atomically claim the pull-sheet print. Only one caller gets claimed=True.

    The app calls this before printing, so the live poll and a mount-time
    reconcile — even in different tabs — never both print the same sheet.
    """
    if get_fulfillment_run(run_id) is None:
        raise HTTPException(404, "Fulfillment run not found")
    return {"claimed": claim_pull_sheet_print(run_id)}


@router.post("/fulfillment-run/{run_id}/release-pull-sheet-print")
def release_pull_sheet_print_endpoint(run_id: str):
    """Undo a claim so a failed pull-sheet print can be retried."""
    if not release_pull_sheet_print(run_id):
        raise HTTPException(404, "Fulfillment run not found")
    return {"ok": True}


@router.get("/fulfillment-run/{run_id}")
def get_fulfillment_run_status(run_id: str):
    """Poll a single run's status (used by the app while a run is in flight)."""
    run = get_fulfillment_run(run_id)
    if run is None:
        raise HTTPException(404, "Fulfillment run not found")
    return _serialize_run(run)


@router.get("/export")
def export_inventory():
    """Full JSON dump of TCGPlayer inventory for backup."""
    locations = export_all()
    return {
        "total": len(locations),
        "locations": locations,
    }
