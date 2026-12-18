"""Selling queued Magic cards to Card Kingdom, in two phases.

Phase one (``initiate``) re-prices the chosen slots against today's buylist,
builds the import CSV, and stages the order. **Nothing leaves eBay.** Card
Kingdom's importer only reports what it will genuinely take once the file is
uploaded, and their buy limits move daily, so ending listings first would risk
unlisting cards they then refuse.

Phase two (``confirm``) runs after the user has submitted the order on
cardkingdom.com. Only then does each sold copy come off eBay, through the same
``EbayAdapter.take_down`` the oversell guard uses -- which decrements a
multi-copy listing rather than ending it, and only ends the listing when the
last copy leaves. The user can drop slots Card Kingdom refused before
confirming, so the takedown covers exactly what was really sold.

This mirrors the confirm-gate ``channel_move`` uses for the TCGplayer
direction, for the same reason: under-listing is safe, over-listing is not.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from pydantic import ValidationError

from app.db import cardkingdom_queue_db, cardkingdom_sell_db, inventory_db
from app.models.card import EbayListingItem
from app.services.cardkingdom_buylist import validate as validate_buylist
from app.services.cardkingdom_export import export_csv
from app.services.cardkingdom_offers import cash_offer_for, listing_item_for_row, resolve_mtg_rows
from app.services.marketplace_adapter import EbayAdapter

logger = logging.getLogger(__name__)

# Card Kingdom will not buy a card in these states, so they never reach the CSV.
_UNSELLABLE_STATUSES = frozenset({"not_buying", "unmatched", "ambiguous", "non_english"})


class SellOrderError(Exception):
    """The order can't be staged as asked (nothing has been changed)."""


def _items_for_slots(storage_locations: list[str]) -> list[tuple[str, EbayListingItem]]:
    """Rebuild listing items for the given slots, in the order given.

    Live inventory wins: reading the slot fresh rather than trusting the queue's
    snapshot means a card that has since sold or been re-graded can't go out on
    the order. A slot with no inventory row falls back to what the queue stored
    for it, which is how cards queued from Review -- scanned but never listed --
    still make it onto a sell order.
    """
    wanted = list(dict.fromkeys(storage_locations))
    remaining = set(wanted)

    rows = {
        row["storage_location"]: row
        for row in inventory_db.get_all_locations(status="available")
        if row.get("storage_location") in remaining and row.get("ebay_item_id")
    }
    by_slot: dict[str, EbayListingItem] = {
        row["storage_location"]: listing_item_for_row(row, card) for row, card in resolve_mtg_rows(list(rows.values()))
    }

    for queued in cardkingdom_queue_db.list_items():
        slot = _slot_from_queue_row(queued)
        if slot in remaining and slot not in by_slot:
            try:
                by_slot[slot] = EbayListingItem.model_validate(queued["item"])
            except ValidationError:
                logger.warning("Queued card %s could not be rebuilt for a sell order", slot)

    return [(slot, by_slot[slot]) for slot in wanted if slot in by_slot]


def _slot_from_queue_row(queued: dict[str, Any]) -> str:
    """A queue row's storage slot ("MTG1-2 #9" is stored; "MTG1-2-9" is the key)."""
    label = queued.get("storage_label")
    if label and " #" in label:
        name, _, position = label.rpartition(" #")
        return f"{name}-{position}"
    return queued.get("item", {}).get("custom_label") or ""


def preview_sell(storage_locations: list[str]) -> dict[str, Any]:
    """Price the given slots against today's buylist without staging anything."""
    pairs = _items_for_slots(storage_locations)
    if not pairs:
        raise SellOrderError("None of those cards are still available to sell.")

    slots = [slot for slot, _ in pairs]
    items = [item for _, item in pairs]
    validation = validate_buylist(items)

    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for slot, item, verdict in zip(slots, items, validation["results"], strict=True):
        cash = cash_offer_for(item, verdict)
        entry = {
            "storage_location": slot,
            "card_name": item.card.display_name,
            "set_name": item.card.display_set_name,
            "finish": item.finish,
            "condition": item.condition,
            "ck_status": verdict.get("status"),
            "ck_cash": cash,
            "ck_variation": verdict.get("variation") or "",
        }
        if verdict.get("status") in _UNSELLABLE_STATUSES or cash is None:
            rejected.append(entry)
        else:
            accepted.append(entry)

    # Slots that resolved to no Magic printing at all never reached validation.
    for slot in storage_locations:
        if slot not in slots:
            rejected.append({"storage_location": slot, "ck_status": "unavailable", "ck_cash": None})

    return {
        "accepted": accepted,
        "rejected": rejected,
        "items_by_slot": {slot: item for slot, item in pairs},
        "estimated_cash": round(sum(entry["ck_cash"] for entry in accepted), 2),
    }


def initiate_sell(storage_locations: list[str]) -> dict[str, Any]:
    """Stage a sell order and hand back the CSV. Touches nothing on eBay."""
    preview = preview_sell(storage_locations)
    accepted = preview["accepted"]
    if not accepted:
        raise SellOrderError("Card Kingdom isn't buying any of those cards right now.")

    accepted_slots = [entry["storage_location"] for entry in accepted]
    items = [preview["items_by_slot"][slot] for slot in accepted_slots]
    try:
        csv_content = export_csv(items)
    except ValueError as exc:
        raise SellOrderError(str(exc)) from exc

    estimated_market = sum((item.card.tcgplayer_price_market or 0.0) for item in items)
    order = cardkingdom_sell_db.create_order(
        uuid.uuid4().hex,
        accepted_slots,
        csv_content,
        card_count=len(accepted_slots),
        line_count=len(csv_content.strip().splitlines()),
        estimated_cash=preview["estimated_cash"],
        estimated_market=round(estimated_market, 2),
    )
    return {"order": order, "accepted": accepted, "rejected": preview["rejected"]}


async def confirm_sell(order_id: str, accepted_locations: list[str] | None = None) -> dict[str, Any]:
    """Take the sold copies off eBay, now that the order really was submitted.

    ``accepted_locations`` narrows the order to what Card Kingdom actually took;
    omitting it confirms every slot the order was staged with. Slots left out
    stay listed and stay on the pull queue.
    """
    order = cardkingdom_sell_db.get_order(order_id)
    if order is None:
        raise SellOrderError(f"No Card Kingdom sell order {order_id}.")
    if order["status"] != cardkingdom_sell_db.STATUS_AWAITING:
        raise SellOrderError(f"That order is already {order['status']}.")

    staged = order["storage_locations"] or []
    slots = [slot for slot in (accepted_locations if accepted_locations is not None else staged) if slot in staged]
    if not slots:
        raise SellOrderError("No cards left to confirm on that order.")

    adapter = EbayAdapter()
    takedowns: list[dict[str, Any]] = []
    failures: list[str] = []
    for slot in slots:
        try:
            result = await adapter.take_down(slot)
        except Exception as exc:  # never abandon the remaining slots mid-order
            logger.warning("Card Kingdom takedown failed for %s: %s", slot, exc)
            takedowns.append({"storage_location": slot, "ok": False, "detail": str(exc)})
            failures.append(slot)
            continue
        takedowns.append({"storage_location": slot, "ok": result.ok, "detail": result.detail})
        if not result.ok:
            failures.append(slot)

    removed = cardkingdom_queue_db.remove_items([_queue_key(slot) for slot in slots])
    error = f"{len(failures)} listing(s) could not be ended: {', '.join(failures)}" if failures else None
    cardkingdom_sell_db.complete_order(order_id, slots, takedowns, error)

    return {
        "order": cardkingdom_sell_db.get_order(order_id),
        "ended": len(slots) - len(failures),
        "failed": failures,
        "queue_removed": removed,
    }


def _queue_key(storage_location: str) -> str:
    """The queue key a slot-derived listing item carries.

    Mirrors ``cardkingdom_offers._storage_assignment`` splitting the slot back
    into label + position, so confirming an order clears the very rows the
    offers view queued.
    """
    label, _, position = storage_location.rpartition("-")
    if label and position.isdigit():
        return cardkingdom_queue_db.slot_queue_key(label, int(position))
    return f"sku:{storage_location}"


def cancel_sell(order_id: str) -> dict[str, Any]:
    """Abandon a staged order. Listings and the pull queue are untouched."""
    order = cardkingdom_sell_db.get_order(order_id)
    if order is None:
        raise SellOrderError(f"No Card Kingdom sell order {order_id}.")
    if order["status"] != cardkingdom_sell_db.STATUS_AWAITING:
        raise SellOrderError(f"That order is already {order['status']}.")
    cardkingdom_sell_db.cancel_order(order_id)
    return {"order": cardkingdom_sell_db.get_order(order_id)}


def open_sell_orders() -> list[dict[str, Any]]:
    return cardkingdom_sell_db.list_orders(cardkingdom_sell_db.STATUS_AWAITING)
