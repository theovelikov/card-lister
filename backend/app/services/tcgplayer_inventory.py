"""
TCGPlayer inventory management: export logging and inventory creation.

Handles recording TCGPlayer exports and creating inventory rows
with storage locations. Separate from CSV generation (tcgplayer_export.py).
"""

from __future__ import annotations

import logging

from app.db.tcgplayer_db import (
    add_export_item,
    add_location,
    location_exists,
    update_location_by_storage,
    upsert_export,
)
from app.db.tcgplayer_db import (
    get_export_items as db_get_export_items,
)
from app.db.tcgplayer_db import (
    get_exports as db_get_exports,
)
from app.models.card import EbayExportSettings, EbayListingItem
from app.services.tcgplayer_export import _find_sku, _get_sku_db, _map_condition

logger = logging.getLogger(__name__)


def record_export(
    session_id: str,
    items: list[EbayListingItem],
    settings: EbayExportSettings,
    language: str = "en",
) -> dict:
    """Record an export and create inventory rows for each card.

    Idempotent: re-exporting the same session replaces the previous
    export log. Inventory rows are deduped on (sku_id + storage_location).

    Returns summary: {export_id, recorded, skipped, total_items}.
    """
    sku_db = _get_sku_db(language)
    export_id = upsert_export(session_id, len(items), language)

    recorded = 0
    skipped = 0

    for item in items:
        card = item.card
        _map_condition(item.condition, item.finish)
        matched_row = _find_sku(item, sku_db)

        sku_id = matched_row.get("TCGplayer Id", "") if matched_row else ""

        # Determine storage location from the item
        storage = ""
        if item.storage:
            storage = f"{item.storage.locationLabel}-{item.storage.position}"
        elif item.custom_label:
            storage = item.custom_label

        if not storage:
            storage = "Unassigned"

        price = item.price

        inventory_id: int | None = None
        if not sku_id:
            skipped += 1
        else:
            # Always try to update an existing row at this storage location
            # so re-exports after changing card identification stay in sync.
            updated_id = update_location_by_storage(
                storage_location=storage,
                tcgplayer_sku_id=sku_id,
                card_name=card.name,
                set_name=card.display_set_name,
                card_number=card.number,
                condition=item.condition,
                finish=item.finish,
            )
            if updated_id is not None:
                inventory_id = updated_id
                recorded += 1
            elif not location_exists(sku_id, storage):
                inventory_id = add_location(
                    tcgplayer_sku_id=sku_id,
                    storage_location=storage,
                    card_name=card.name,
                    set_name=card.display_set_name,
                    card_number=card.number,
                    condition=item.condition,
                    finish=item.finish,
                )
                recorded += 1
            else:
                skipped += 1

        # Always log the export item
        add_export_item(
            export_id=export_id,
            tcgplayer_sku_id=sku_id,
            card_name=card.name,
            set_name=card.display_set_name,
            card_number=card.number,
            condition=item.condition,
            finish=item.finish,
            quantity=item.quantity,
            price=price,
            storage_location=storage,
            inventory_id=inventory_id,
        )

    logger.info(
        "Recorded TCGPlayer export %s: %d items, %d new inventory, %d skipped",
        session_id,
        len(items),
        recorded,
        skipped,
    )

    return {
        "export_id": export_id,
        "recorded": recorded,
        "skipped": skipped,
        "total_items": len(items),
    }


def get_exports() -> list[dict]:
    """List all TCGPlayer exports, newest first."""
    return db_get_exports()


def get_export_detail(export_id: int) -> list[dict]:
    """Get items for a specific export."""
    return db_get_export_items(export_id)
