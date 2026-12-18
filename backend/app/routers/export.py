"""Export API endpoints for eBay and TCGPlayer."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import asdict
from email.utils import formatdate
from urllib.parse import quote

import requests
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from app.config import DATA_DIR
from app.db import cardkingdom_queue_db, inventory_db
from app.models.card import EbayExportSettings, EbayListingItem
from app.routers.etag import etag_json_response
from app.services.cardkingdom_buylist import validate as validate_cardkingdom_buylist
from app.services.cardkingdom_export import export_csv as cardkingdom_export_csv
from app.services.cardkingdom_offers import (
    listing_item_for_row,
    load_cached_offers,
    resolve_mtg_rows,
    run_cardkingdom_offer_scan,
)
from app.services.cardkingdom_sell import (
    SellOrderError,
    cancel_sell,
    confirm_sell,
    initiate_sell,
    open_sell_orders,
)
from app.services.ebay_auth import get_auth_status
from app.services.ebay_cache_analysis import find_broken_titles, find_duplicate_titles
from app.services.ebay_export import CARDS_WITHOUT_PHOTOS_HEADER, cards_without_photos
from app.services.ebay_export import export_csv as ebay_export_csv
from app.services.ebay_inventory import bulk_publish
from app.services.ebay_inventory_cache import (
    cache_age_seconds,
    fetch_and_cache_inventory,
    is_cache_stale,
    load_cache,
    sellable_items,
)
from app.services.ebay_trading_api import revise_titles
from app.services.tcgplayer_export import TcgplayerExport
from app.services.tcgplayer_export import build_export as build_tcgplayer_export

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/export", tags=["export"])

# Persisted copy of the most recent TCGPlayer export, so the browser extension
# (Pokemon Card Lister TCGplayer Inventory Loader) can pull it from localhost
# instead of forcing the user through a file picker. Lives under the gitignored
# data dir; best-effort and never blocks the export response.
_TCG_EXPORT_DIR = DATA_DIR / "exports"
_TCG_LATEST_CSV = _TCG_EXPORT_DIR / "tcgplayer_pokemon_inventory.csv"
_TCG_LATEST_NAME = _TCG_EXPORT_DIR / "tcgplayer_pokemon_inventory.filename.txt"
_TCG_DEFAULT_FILENAME = "tcgplayer_pokemon_inventory.csv"


def _save_latest_tcgplayer_csv(csv_content: str, filename: str | None = None) -> None:
    """Write the latest TCGPlayer CSV to disk for the extension bridge (best-effort)."""
    try:
        _TCG_EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        _TCG_LATEST_CSV.write_text(csv_content, encoding="utf-8")
        # Remember the name the browser saved it under, so the extension can
        # show the user which download it's about to re-import.
        _TCG_LATEST_NAME.write_text(filename or _TCG_DEFAULT_FILENAME, encoding="utf-8")
    except OSError as e:
        logger.warning("Could not persist latest TCGPlayer CSV: %s", e)


def _latest_tcgplayer_filename() -> str:
    try:
        name = _TCG_LATEST_NAME.read_text(encoding="utf-8").strip()
    except OSError:
        return _TCG_DEFAULT_FILENAME
    # Header-safe: it goes into Content-Disposition.
    name = name.replace('"', "").replace("\r", "").replace("\n", "")
    return name or _TCG_DEFAULT_FILENAME


class ExportRequest(BaseModel):
    items: list[EbayListingItem]
    settings: EbayExportSettings = EbayExportSettings()
    language: str = "en"
    record_inventory: bool = False
    session_id: str | None = None
    session_ids: list[str] | None = None
    # Name the browser will save the download under (client-generated); kept
    # with the bridge copy so the extension can identify the file.
    filename: str | None = None
    # Per-publish picture override, set by the checkbox next to Publish: list the
    # matched card's catalog art plus a generic card back instead of the scans.
    use_catalog_images: bool = False


def _build_preview_response(csv_content: str, item_count: int) -> dict:
    lines = csv_content.strip().split("\n")
    return {
        "total_items": item_count,
        "headers": lines[0] if lines else "",
        "preview_rows": lines[1:6] if len(lines) > 1 else [],
        "full_csv": csv_content,
    }


@router.post("/csv")
def export_to_csv(request: ExportRequest):
    """Generate an eBay File Exchange CSV for the given listing items."""
    if not request.items:
        raise HTTPException(400, "No items to export")

    csv_content = ebay_export_csv(request.items, request.settings, language=request.language)

    return StreamingResponse(
        iter([csv_content]),
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=ebay_pokemon_listings.csv",
            CARDS_WITHOUT_PHOTOS_HEADER: str(cards_without_photos(request.items)),
        },
    )


@router.post("/csv/preview")
def preview_csv(request: ExportRequest):
    """Preview the CSV content without downloading."""
    if not request.items:
        raise HTTPException(400, "No items to preview")

    csv_content = ebay_export_csv(request.items, request.settings, language=request.language)
    return _build_preview_response(csv_content, len(request.items))


_SKIPPED_DETAIL_LIMIT = 25


def _skipped_payload(export: TcgplayerExport) -> list[dict[str, str | int]]:
    return [asdict(card) for card in export.skipped]


@router.post("/tcgplayer/csv")
def export_tcgplayer_csv(request: ExportRequest):
    """Generate a TCGPlayer Seller Portal CSV for the given listing items."""
    if not request.items:
        raise HTTPException(400, "No items to export")

    export = build_tcgplayer_export(request.items, request.settings, language=request.language)
    skipped = _skipped_payload(export)
    if not export.exported:
        raise HTTPException(
            422,
            {"message": "None of these cards could be matched to a TCGplayer product", "skipped": skipped},
        )

    _save_latest_tcgplayer_csv(export.csv, filename=request.filename)

    if request.record_inventory:
        from app.services.tcgplayer_inventory import record_export

        if request.session_ids:
            from collections import defaultdict

            by_session: dict[str, list[EbayListingItem]] = defaultdict(list)
            for item in export.exported:
                sid = item.source_session_id
                if sid:
                    by_session[sid].append(item)
            for sid, session_items in by_session.items():
                record_export(
                    session_id=sid,
                    items=session_items,
                    settings=request.settings,
                    language=request.language,
                )
        elif request.session_id:
            record_export(
                session_id=request.session_id,
                items=export.exported,
                settings=request.settings,
                language=request.language,
            )

    return StreamingResponse(
        iter([export.csv]),
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=tcgplayer_pokemon_inventory.csv",
            "X-Tcgplayer-Skipped": quote(json.dumps(skipped[:_SKIPPED_DETAIL_LIMIT])),
            "X-Tcgplayer-Skipped-Count": str(len(skipped)),
            "X-Tcgplayer-Skipped-Indexes": ",".join(str(card["index"]) for card in skipped),
        },
    )


@router.get("/tcgplayer/csv/latest")
async def get_latest_tcgplayer_csv():
    """Return the most recently exported TCGPlayer CSV.

    Convenience bridge for the browser extension, which fetches this from
    127.0.0.1 so the user can load inventory into the TCGPlayer Seller Portal
    without re-picking the file. Returns 404 until a TCGPlayer export has run.
    """
    if not _TCG_LATEST_CSV.exists():
        raise HTTPException(404, "No TCGPlayer CSV has been exported yet")

    csv_content = await asyncio.to_thread(_TCG_LATEST_CSV.read_text, encoding="utf-8")
    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{_latest_tcgplayer_filename()}"',
            "Last-Modified": formatdate(_TCG_LATEST_CSV.stat().st_mtime, usegmt=True),
        },
    )


@router.post("/tcgplayer/csv/preview")
def preview_tcgplayer_csv(request: ExportRequest):
    """Preview the TCGPlayer CSV content without downloading."""
    if not request.items:
        raise HTTPException(400, "No items to preview")

    export = build_tcgplayer_export(request.items, request.settings, language=request.language)
    return {**_build_preview_response(export.csv, len(request.items)), "skipped": _skipped_payload(export)}


@router.post("/cardkingdom/csv")
def export_cardkingdom_csv(request: ExportRequest):
    """Generate a Card Kingdom buylist CSV for English Magic cards."""
    if not request.items:
        raise HTTPException(400, "No items to export")

    try:
        csv_content = cardkingdom_export_csv(request.items, language=request.language)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    return StreamingResponse(
        iter([csv_content]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=cardkingdom_mtg_buylist.csv"},
    )


@router.post("/cardkingdom/validate")
def validate_cardkingdom(request: ExportRequest):
    """Validate Magic listings against Card Kingdom's current public buylist."""
    if not request.items:
        raise HTTPException(400, "No items to validate")
    try:
        cardkingdom_export_csv(request.items, language=request.language)
        return validate_cardkingdom_buylist(request.items)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except requests.RequestException as exc:
        raise HTTPException(502, "Could not load Card Kingdom's current buylist") from exc


class CardkingdomQueueRequest(BaseModel):
    # The listing items exactly as Review built them; kept whole so the export
    # can re-validate them later without their session.
    items: list[dict]


class CardkingdomQueueRemoveRequest(BaseModel):
    keys: list[str]


@router.get("/cardkingdom/queue")
async def get_cardkingdom_queue():
    """Return every card waiting to go out on the next Card Kingdom order."""
    items = await asyncio.to_thread(cardkingdom_queue_db.list_items)
    return {
        "items": items,
        "count": len(items),
        "total_quantity": sum(int(row["quantity"] or 0) for row in items),
    }


@router.post("/cardkingdom/queue")
async def add_to_cardkingdom_queue(request: CardkingdomQueueRequest):
    """Park cards on the queue instead of exporting them now."""
    if not request.items:
        raise HTTPException(400, "No items to queue")
    return await asyncio.to_thread(cardkingdom_queue_db.add_items, request.items)


@router.post("/cardkingdom/queue/remove")
async def remove_from_cardkingdom_queue(request: CardkingdomQueueRemoveRequest):
    """Take specific cards back off the queue."""
    if not request.keys:
        raise HTTPException(400, "No queue keys given")
    removed = await asyncio.to_thread(cardkingdom_queue_db.remove_items, request.keys)
    return {"removed": removed, "count": await asyncio.to_thread(cardkingdom_queue_db.count)}


@router.delete("/cardkingdom/queue")
async def clear_cardkingdom_queue():
    """Empty the queue once its order has been submitted."""
    removed = await asyncio.to_thread(cardkingdom_queue_db.clear)
    return {"removed": removed, "count": 0}


# ── Card Kingdom buy offers on eBay-listed Magic ───────────────────


class CardkingdomSlotsRequest(BaseModel):
    # Storage slots ("MTG1-2-9") — the physical-copy key the offers view,
    # the pull queue and the eBay takedown all address a card by.
    storage_locations: list[str]


class CardkingdomConfirmRequest(BaseModel):
    # Omit to confirm every slot the order was staged with; pass a subset to
    # drop the cards Card Kingdom refused after the CSV was uploaded.
    accepted_locations: list[str] | None = None


@router.post("/cardkingdom/offers/scan")
async def scan_cardkingdom_offers(
    force_enrich: bool = Query(False, description="Re-pull TCGplayer prices instead of using the 24h cache"),
):
    """Price every eBay-listed English Magic card against the live buylist."""
    try:
        return await asyncio.to_thread(run_cardkingdom_offer_scan, force_enrich)
    except requests.RequestException as exc:
        raise HTTPException(502, "Could not load Card Kingdom's current buylist") from exc


@router.get("/cardkingdom/offers/cached")
async def get_cached_cardkingdom_offers():
    """The last offer scan, minus copies that have since sold."""
    cached = await asyncio.to_thread(load_cached_offers)
    if cached is None:
        raise HTTPException(404, "No Card Kingdom offer scan yet. Run a scan first.")
    return cached


@router.post("/cardkingdom/queue/from-slots")
async def queue_cardkingdom_slots(request: CardkingdomSlotsRequest):
    """Queue eBay-listed copies by storage slot.

    The offers view sends slots rather than whole listing items: the backend
    already knows how to rebuild them, and a scan of a full shelf would
    otherwise round-trip thousands of card objects through the browser.
    """
    if not request.storage_locations:
        raise HTTPException(400, "No storage slots given")

    def _build() -> list[dict]:
        wanted = set(request.storage_locations)
        rows = [
            row
            for row in inventory_db.get_all_locations(status="available")
            if row.get("storage_location") in wanted and row.get("ebay_item_id")
        ]
        return [listing_item_for_row(row, card).model_dump() for row, card in resolve_mtg_rows(rows)]

    items = await asyncio.to_thread(_build)
    if not items:
        raise HTTPException(400, "None of those slots hold an available Magic card")
    return await asyncio.to_thread(cardkingdom_queue_db.add_items, items)


# ── Card Kingdom sell orders ───────────────────────────────────────


@router.get("/cardkingdom/sell/open")
async def get_open_cardkingdom_sell_orders():
    """Orders staged but not yet confirmed — their cards are still on eBay."""
    orders = await asyncio.to_thread(open_sell_orders)
    return {"orders": orders, "count": len(orders)}


@router.post("/cardkingdom/sell/initiate")
async def initiate_cardkingdom_sell(request: CardkingdomSlotsRequest):
    """Re-price the chosen slots, build the CSV and stage the order.

    Deliberately does not touch eBay: Card Kingdom's importer only reports what
    it will really take once the file is uploaded.
    """
    if not request.storage_locations:
        raise HTTPException(400, "No storage slots given")
    try:
        return await asyncio.to_thread(initiate_sell, request.storage_locations)
    except SellOrderError as exc:
        raise HTTPException(400, str(exc)) from exc
    except requests.RequestException as exc:
        raise HTTPException(502, "Could not load Card Kingdom's current buylist") from exc


@router.post("/cardkingdom/sell/{order_id}/confirm")
async def confirm_cardkingdom_sell(order_id: str, request: CardkingdomConfirmRequest):
    """Take the sold copies off eBay, now that the order really was submitted."""
    try:
        return await confirm_sell(order_id, request.accepted_locations)
    except SellOrderError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/cardkingdom/sell/{order_id}/cancel")
async def cancel_cardkingdom_sell(order_id: str):
    """Abandon a staged order. Listings and the pull queue are untouched."""
    try:
        return await asyncio.to_thread(cancel_sell, order_id)
    except SellOrderError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/ebay-api/status")
def ebay_publish_status():
    """Check if the user is connected to eBay and can publish."""
    status = get_auth_status()
    return {
        "can_publish": status["connected"],
        "sandbox": status.get("sandbox", False),
        "username": status.get("username"),
    }


@router.post("/ebay-api/bulk-publish")
async def bulk_publish_to_ebay(request: ExportRequest):
    """Publish multiple cards to eBay using stored OAuth tokens."""
    if not request.items:
        raise HTTPException(400, "No items to publish")

    result = await bulk_publish(
        request.items,
        request.settings,
        request.language,
        use_catalog_images=request.use_catalog_images,
    )
    return result


# ── Inventory cache endpoints ──────────────────────────────────────


@router.post("/ebay-api/inventory/refresh")
async def refresh_inventory_cache():
    """Fetch all inventory items from eBay and cache locally.

    Long-running (~45-90s for ~4400 items at 100/page).
    """
    try:
        cache_data = await fetch_and_cache_inventory()
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))

    # Fresh inventory changes listing health, aging and per-listing diagnoses,
    # so recompute the Performance dashboard in the background (non-blocking,
    # single-flight). Matches the order-sync trigger in routers/inventory/orders.
    from app.services.portfolio_analytics import rebuild_dashboard_async

    rebuild_dashboard_async()

    return {
        "status": "ok",
        **cache_data["metadata"],
    }


@router.get("/ebay-api/inventory/cache")
async def get_inventory_cache(
    request: Request,
    include_items: bool = Query(False, description="Include the full items array"),
):
    """Return cached inventory metadata (and optionally all items)."""

    def _do_cache():
        cached = load_cache()
        if cached is None:
            return None
        # Only surface live, in-stock listings — a sold/shipped card must not show
        # here as if it's still listed. sellable_items applies the status + stock
        # gates; total_items reflects that count so the UI header matches the rows.
        live = sellable_items(cached)
        resp: dict = {
            "metadata": cached["metadata"],
            "total_items": len(live),
            "is_stale": is_cache_stale(),
            "age_seconds": round(cache_age_seconds() or 0),
        }
        if include_items:
            from app.services.card_matching import _build_inventory_lookup
            from app.services.listing_health import resolve_display_condition

            inv_lookup = _build_inventory_lookup()
            resp["items"] = [{**it, "condition": resolve_display_condition(it, inv_lookup)} for it in live]
        return resp

    resp = await asyncio.to_thread(_do_cache)
    if resp is None:
        raise HTTPException(
            status_code=404,
            detail="No inventory cache. Call POST /refresh first.",
        )
    return etag_json_response(request, resp, unhashed=frozenset({"age_seconds"}))


_duplicate_titles_memo: tuple[dict, list[dict]] | None = None


def _duplicate_titles(cached: dict) -> list[dict]:
    global _duplicate_titles_memo
    memo = _duplicate_titles_memo
    if memo is not None and memo[0] is cached:
        return memo[1]
    duplicates = find_duplicate_titles(cached)
    _duplicate_titles_memo = (cached, duplicates)
    return duplicates


@router.get("/ebay-api/inventory/duplicates")
async def get_duplicate_titles():
    """Find items with duplicate titles in the cached inventory."""

    def _do_duplicates():
        cached = load_cache()
        if cached is None:
            return None, None
        return cached, _duplicate_titles(cached)

    cached, duplicates = await asyncio.to_thread(_do_duplicates)
    if cached is None:
        raise HTTPException(
            status_code=404,
            detail="No inventory cache. Call POST /refresh first.",
        )

    return {
        "total_duplicates": len(duplicates),
        "total_affected_items": sum(d["count"] for d in duplicates),
        "is_stale": is_cache_stale(),
        "cache_fetched_at": cached["metadata"]["fetched_at_iso"],
        "groups": duplicates,
    }


@router.get("/ebay-api/inventory/broken-titles")
async def get_broken_titles():
    """Find listings with broken titles (missing card name) and suggest fixes."""

    def _do_broken():
        cached = load_cache()
        if cached is None:
            return None
        return find_broken_titles(cached)

    broken = await asyncio.to_thread(_do_broken)
    if broken is None:
        raise HTTPException(
            status_code=404,
            detail="No inventory cache. Call POST /refresh first.",
        )

    return {
        "total_broken": len(broken),
        "items": broken,
    }


class ReviseRequest(BaseModel):
    fixes: list[dict]


@router.post("/ebay-api/inventory/fix-titles")
async def fix_broken_titles(request: ReviseRequest):
    """Revise broken listing titles on eBay.

    Expects a list of {item_id, new_title} dicts.
    """
    if not request.fixes:
        raise HTTPException(400, "No fixes to apply")

    try:
        result = await revise_titles(request.fixes)
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))

    return result
