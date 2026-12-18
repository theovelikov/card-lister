"""
Cross-channel card moves: relocate physical cards between eBay and TCGplayer.

A physical card is identified by its ``storage_location`` (e.g. "Box1-5-23"),
which both inventory DBs store. Moving a card keeps that slot and transfers it
between the eBay inventory table (live API) and the TCGplayer inventory table
(CSV-driven, no live API).

Two directions, handled asymmetrically because eBay applies instantly while
TCGplayer only updates after the user uploads a CSV to the Seller Portal:

- eBay -> TCGplayer (immediate): reduce/end the eBay listing live, create the
  TCGplayer rows, and return an "Add to Quantity" CSV. Worst case during the
  CSV lag is the card being briefly unlisted on both — under-listing, safe.

- TCGplayer -> eBay (confirm-gate): stage the TCGplayer rows as 'pending_move'
  and return a removal CSV, but do NOT create the eBay listing yet. Only when
  the user confirms they uploaded the removal CSV do we publish to eBay and
  delete the staged rows. This prevents the card being sellable on both.

State for in-flight moves lives in the ``channel_moves`` table (inventory_db).
"""

from __future__ import annotations

import csv
import io
import logging
from dataclasses import dataclass
from typing import Any

from app.db import inventory_db, tcgplayer_db
from app.db.database import get_connection as get_card_connection
from app.db.settings_db import get_ebay_export_settings
from app.models.card import Card, EbayExportSettings, EbayListingItem
from app.services import scan_preview_index
from app.services.ebay_inventory import bulk_publish
from app.services.ebay_trading_listings import end_listing
from app.services.ebay_trading_revise import revise_listing
from app.services.price_enrichment import compute_listing_price
from app.services.tcgplayer_export import (
    CSV_HEADERS,
    _get_sku_db,
    find_sku_for_finish,
    generate_correction_csv,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PreparedMoveItem:
    """One staged TCGplayer row prepared for an eBay publish attempt."""

    row_id: int
    storage_location: str | None
    listing: EbayListingItem


@dataclass(frozen=True)
class PublishOutcome:
    """Normalized result for a single physical card publish attempt."""

    item: PreparedMoveItem
    succeeded: bool
    result: dict[str, Any]


def _publish_succeeded(result: dict[str, Any]) -> bool:
    """Return whether a single-item bulk result confirms a live eBay listing."""
    outcomes = result.get("results") or []
    if outcomes:
        return any(entry.get("status") in {"published", "updated_existing"} for entry in outcomes)
    # Some adapters/tests return counters without item details. Accept those
    # only when they report no errors.
    return result.get("errors", 0) == 0 and (result.get("published", 0) + result.get("updated_existing", 0)) > 0


async def _publish_prepared_items(
    items: list[PreparedMoveItem], settings: EbayExportSettings, language: str
) -> list[PublishOutcome]:
    """Publish independently so a failed card cannot consume a successful one."""
    outcomes: list[PublishOutcome] = []
    for item in items:
        try:
            result = await bulk_publish([item.listing], settings, language)
        except Exception as exc:
            logger.warning("eBay publish failed for %s: %s", item.storage_location, exc)
            result = {"published": 0, "updated_existing": 0, "errors": 1, "results": [], "error": str(exc)}
        outcomes.append(PublishOutcome(item=item, succeeded=_publish_succeeded(result), result=result))
    return outcomes


# ---------------------------------------------------------------------------
# CSV helpers
# ---------------------------------------------------------------------------


def _build_add_csv(additions: list[dict], language: str = "en") -> str:
    """Build a TCGplayer "Add to Quantity" CSV for the given SKUs.

    Each addition: ``{sku_id, quantity, price?}``. Quantities are summed per
    SKU. Identity columns come from the bundled catalog (``sku_db.by_id``), the
    same index ``generate_correction_csv`` uses. SKUs missing from the catalog
    are skipped (they cannot be imported by TCGplayer without a TCGplayer Id).
    """
    sku_db = _get_sku_db(language)

    merged: dict[str, dict] = {}
    for add in additions:
        sku_id = add.get("sku_id")
        if not sku_id:
            continue
        entry = merged.setdefault(sku_id, {"quantity": 0, "price": None})
        entry["quantity"] += int(add.get("quantity", 1))
        if entry["price"] is None and add.get("price") is not None:
            entry["price"] = add["price"]

    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=CSV_HEADERS)
    writer.writeheader()

    for sku_id, entry in merged.items():
        catalog_row = sku_db.by_id.get(sku_id)
        if not catalog_row:
            continue
        row = {h: catalog_row.get(h, "") for h in CSV_HEADERS}
        row["Add to Quantity"] = str(entry["quantity"])
        row["TCG Marketplace Price"] = f"{entry['price']:.2f}" if entry["price"] else ""
        writer.writerow(row)

    return output.getvalue()


def _card_summary_entry(row: dict, sku_id: str | None = None) -> dict:
    """A compact, UI-facing description of one moved card."""
    return {
        "storage_location": row.get("storage_location"),
        "card_name": row.get("card_name"),
        "set_name": row.get("set_name"),
        "card_number": row.get("card_number"),
        "condition": row.get("condition"),
        "finish": row.get("finish"),
        "tcgplayer_sku_id": sku_id if sku_id is not None else row.get("tcgplayer_sku_id"),
    }


def _load_settings() -> EbayExportSettings:
    """Resolve persisted eBay export settings, falling back to model defaults."""
    raw = get_ebay_export_settings()
    return EbayExportSettings(**(raw or {}))


def _lookup_card(number: str, set_name: str, language: str = "en") -> Card | None:
    """Resolve a Card from cards.db by (number, set_name), preferring the language."""
    if not number or not set_name:
        return None
    conn = get_card_connection()  # already sets row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT * FROM cards WHERE number = ? AND set_name = ?",
            (number, set_name),
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        return None
    want = "ja" if language == "ja" else "en"
    chosen = next((r for r in rows if (r["language"] or "en") == want), rows[0])
    return Card.from_row(dict(chosen))


# ---------------------------------------------------------------------------
# eBay -> TCGplayer (immediate)
# ---------------------------------------------------------------------------


async def move_ebay_to_tcg(location_ids: list[int], language: str = "en") -> dict:
    """Move selected eBay inventory rows to TCGplayer.

    Reduces (or ends) the source eBay listing live, creates TCGplayer rows at
    the same storage locations, and returns an "Add to Quantity" CSV to upload.
    """
    open_locs = inventory_db.storage_locations_in_open_moves()

    moved: list[dict] = []
    skipped: list[dict] = []
    unmatched: list[dict] = []

    for loc_id in location_ids:
        row = inventory_db.get_location_by_id(loc_id)
        if row is None or row.get("status") != "available":
            skipped.append({"location_id": loc_id, "reason": "not_available"})
            continue
        storage = row.get("storage_location")
        if storage in open_locs:
            skipped.append({"location_id": loc_id, "reason": "in_open_move"})
            continue
        sku_id = find_sku_for_finish(
            row.get("set_name", ""),
            row.get("card_number", ""),
            row.get("condition", ""),
            row.get("finish", ""),
            language,
        )
        if not sku_id:
            unmatched.append(_card_summary_entry(row))
            continue
        moved.append({**row, "sku_id": sku_id})

    if not moved:
        return {
            "status": "ok",
            "moved": 0,
            "skipped": skipped,
            "unmatched": unmatched,
            "source_updates": [],
            "add_csv": "",
            "move_id": None,
        }

    # 1. Mark the moved eBay rows ended so the source available count drops.
    moved_ids = [m["id"] for m in moved]
    inventory_db.mark_rows_ended(moved_ids)

    # 2. Reduce (or end) each affected eBay listing to its remaining available count.
    source_updates: list[dict] = []
    affected_item_ids = {m.get("ebay_item_id") for m in moved if m.get("ebay_item_id")}
    for item_id in affected_item_ids:
        remaining = inventory_db.count_available_for_listing(item_id)
        try:
            if remaining <= 0:
                result = await end_listing(item_id)
                source_updates.append({"ebay_item_id": item_id, "action": "ended", "status": result.get("status")})
            else:
                result = await revise_listing(item_id, quantity=remaining)
                source_updates.append(
                    {
                        "ebay_item_id": item_id,
                        "action": "revised",
                        "new_quantity": remaining,
                        "status": result.get("status"),
                    }
                )
        except Exception as e:  # eBay API failure — surface, don't abort the move
            logger.warning("eBay source update failed for %s: %s", item_id, e)
            source_updates.append({"ebay_item_id": item_id, "action": "error", "error": str(e)})

    # 3. Create the TCGplayer rows at the same storage locations (idempotent).
    for m in moved:
        if not tcgplayer_db.location_exists(m["sku_id"], m["storage_location"]):
            tcgplayer_db.add_location(
                tcgplayer_sku_id=m["sku_id"],
                storage_location=m["storage_location"],
                card_name=m.get("card_name", ""),
                set_name=m.get("set_name", ""),
                card_number=m.get("card_number", ""),
                condition=m.get("condition", ""),
                finish=m.get("finish", ""),
            )

    # 4. Build the "Add to Quantity" CSV and record the move.
    add_csv = _build_add_csv([{"sku_id": m["sku_id"], "quantity": 1} for m in moved], language)
    move_id = inventory_db.insert_channel_move(
        direction="ebay_to_tcg",
        status="completed",
        storage_locations=[m["storage_location"] for m in moved],
        ebay_row_ids=moved_ids,
        add_csv=add_csv,
        card_summary=[_card_summary_entry(m, m["sku_id"]) for m in moved],
        language=language,
    )

    return {
        "status": "ok",
        "moved": len(moved),
        "skipped": skipped,
        "unmatched": unmatched,
        "source_updates": source_updates,
        "add_csv": add_csv,
        "move_id": move_id,
    }


# ---------------------------------------------------------------------------
# TCGplayer -> eBay (confirm-gate)
# ---------------------------------------------------------------------------


def _scan_images_for_slot(storage_location: str) -> list[str]:
    """Original scanned photo(s) for a slot — front, then back if present.

    Returns ``/uploads/...`` paths or ``data:`` URIs (both consumable by the
    eBay publish path), so a staged move inherits the photo the user already
    took when scanning, without a re-upload.
    """
    urls: list[str] = []
    for side in ("front", "back"):
        try:
            preview = scan_preview_index.get_preview(storage_location, side)
        except Exception:
            preview = None
        if preview:
            urls.append(preview)
    return urls


def initiate_tcg_to_ebay(
    location_ids: list[int],
    images: dict[str, list[str]] | None = None,
    language: str = "en",
) -> dict:
    """Stage a TCGplayer -> eBay move (does NOT publish to eBay yet).

    Marks the TCGplayer rows 'pending_move' and returns a removal CSV. The eBay
    listing is created only on ``confirm_move`` once the user attests the
    removal CSV was uploaded. ``images`` maps storage_location -> image URLs and
    is stored for use at publish time; slots without an uploaded image fall back
    to the original session scan photo.
    """
    images = images or {}
    open_locs = inventory_db.storage_locations_in_open_moves()

    staged: list[dict] = []
    skipped: list[dict] = []

    for loc_id in location_ids:
        row = tcgplayer_db.get_location_by_id(loc_id)
        if row is None or row.get("status") != "available":
            skipped.append({"location_id": loc_id, "reason": "not_available"})
            continue
        if row.get("storage_location") in open_locs:
            skipped.append({"location_id": loc_id, "reason": "in_open_move"})
            continue
        staged.append(row)

    if not staged:
        return {"status": "ok", "staged": 0, "skipped": skipped, "removal_csv": "", "move_id": None}

    # Fall back to the session scan photo for any staged slot the user didn't
    # upload an image for, so the eBay listing still gets a picture.
    resolved_images = dict(images)
    for r in staged:
        storage = r.get("storage_location")
        if storage and not resolved_images.get(storage):
            scan_imgs = _scan_images_for_slot(storage)
            if scan_imgs:
                resolved_images[storage] = scan_imgs
    images = resolved_images

    staged_ids = [r["id"] for r in staged]
    tcgplayer_db.mark_pending_move(staged_ids)

    # Removal CSV: negative "Add to Quantity" per source SKU.
    sku_counts: dict[str, int] = {}
    for r in staged:
        sku_counts[r["tcgplayer_sku_id"]] = sku_counts.get(r["tcgplayer_sku_id"], 0) + 1
    removal_csv = generate_correction_csv(
        [{"old_sku_id": sku, "quantity": qty} for sku, qty in sku_counts.items()],
        language,
        listing_prices=tcgplayer_db.get_latest_export_prices(),
    )

    move_id = inventory_db.insert_channel_move(
        direction="tcg_to_ebay",
        status="awaiting_confirmation",
        storage_locations=[r["storage_location"] for r in staged],
        tcg_row_ids=staged_ids,
        removal_csv=removal_csv,
        images=images,
        card_summary=[_card_summary_entry(r) for r in staged],
        language=language,
    )

    return {
        "status": "awaiting_confirmation",
        "staged": len(staged),
        "skipped": skipped,
        "removal_csv": removal_csv,
        "move_id": move_id,
    }


async def confirm_move(move_id: int) -> dict:
    """Confirm a staged TCGplayer -> eBay move: publish to eBay, delete TCG rows.

    Idempotent: confirming an already-completed move is a no-op.
    """
    move = inventory_db.get_channel_move(move_id)
    if move is None:
        return {"status": "error", "error": "move_not_found", "move_id": move_id}
    if move["status"] == "completed":
        return {"status": "completed", "move_id": move_id, "already": True}
    if move["direction"] == "oversell_removal":
        # The card sold on another channel; this move only tracks the TCGplayer
        # removal-CSV upload. Confirming = the user uploaded it, so delete the
        # staged rows. (Never reverts to available — the copy is genuinely gone.)
        removed = tcgplayer_db.delete_pending_move_locations(move.get("tcg_row_ids") or [])
        inventory_db.update_channel_move_status(move_id, "completed")
        return {"status": "completed", "move_id": move_id, "removed": removed}
    if move["direction"] != "tcg_to_ebay":
        # eBay -> TCG moves complete at creation; nothing to confirm.
        return {"status": move["status"], "move_id": move_id, "already": True}

    settings = _load_settings()
    images = move.get("images") or {}
    summary = move.get("card_summary") or []
    tcg_row_ids = move.get("tcg_row_ids") or []
    language = move.get("language") or "en"

    prepared: list[PreparedMoveItem] = []
    unmatched: list[dict] = []

    # The stored arrays are parallel. Rows deleted by an earlier partial
    # confirmation are intentionally ignored, making confirmation resumable.
    for row_id, entry in zip(tcg_row_ids, summary, strict=False):
        row = tcgplayer_db.get_location_by_id(row_id)
        if row is None or row.get("status") != "pending_move":
            continue
        card = _lookup_card(entry.get("card_number", ""), entry.get("set_name", ""), language)
        if card is None:
            unmatched.append(entry)
            continue
        condition = entry.get("condition") or "NM"
        finish = entry.get("finish") or "Normal"
        storage = entry.get("storage_location")
        prepared.append(
            PreparedMoveItem(
                row_id=row_id,
                storage_location=storage,
                listing=EbayListingItem(
                    card=card,
                    condition=condition,
                    finish=finish,
                    price=compute_listing_price(card, settings, condition, finish),
                    quantity=1,
                    custom_label=storage,
                    image_urls=images.get(storage, []) if storage else [],
                ),
            )
        )

    if not prepared:
        if not unmatched:
            inventory_db.update_channel_move_status(move_id, "completed")
            return {"status": "completed", "move_id": move_id, "already": True}
        return {
            "status": "error",
            "error": "no_cards_matched",
            "move_id": move_id,
            "unmatched": unmatched,
        }

    outcomes = await _publish_prepared_items(prepared, settings, language)
    completed_ids = [outcome.item.row_id for outcome in outcomes if outcome.succeeded]
    tcgplayer_db.delete_pending_move_locations(completed_ids)

    failed = [outcome for outcome in outcomes if not outcome.succeeded]
    status = "completed" if not failed and not unmatched else "partial"
    if status == "completed":
        inventory_db.update_channel_move_status(move_id, "completed")

    results = [entry for outcome in outcomes for entry in (outcome.result.get("results") or [])]

    return {
        "status": status,
        "move_id": move_id,
        "published": sum(outcome.result.get("published", 0) for outcome in outcomes),
        "updated_existing": sum(outcome.result.get("updated_existing", 0) for outcome in outcomes),
        "errors": len(failed),
        "completed": len(completed_ids),
        "pending": len(failed) + len(unmatched),
        "unmatched": unmatched,
        "results": results,
    }


def cancel_move(move_id: int) -> dict:
    """Cancel a staged TCGplayer -> eBay move: revert pending rows to available."""
    move = inventory_db.get_channel_move(move_id)
    if move is None:
        return {"status": "error", "error": "move_not_found", "move_id": move_id}
    if move["status"] != "awaiting_confirmation":
        return {"status": move["status"], "move_id": move_id, "already": True}

    if move["direction"] == "tcg_to_ebay":
        tcgplayer_db.unmark_pending_move(move.get("tcg_row_ids") or [])
    inventory_db.update_channel_move_status(move_id, "cancelled")
    return {"status": "cancelled", "move_id": move_id}


def list_open_moves() -> list[dict]:
    """List moves awaiting confirmation (the Pending Moves panel feed)."""
    return inventory_db.get_channel_moves(status="awaiting_confirmation")
