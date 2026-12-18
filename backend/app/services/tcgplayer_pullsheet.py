"""
TCGPlayer pull sheet CSV parser.

Parses pull sheets exported from TCGPlayer Seller Portal and matches
them against the local TCGPlayer inventory to provide storage locations
for order fulfillment.

Pull sheet format:
  Headers: Product Line, Product Name, Condition, Number, Set, Rarity,
           Quantity, Main Photo URL, Set Release Date, SkuId, Order Quantity

  Order Quantity column: "OrderID:Qty | OrderID:Qty | ..."
  Last row: "Orders Contained in Pull Sheet:,OrderID|OrderID|..."
"""

from __future__ import annotations

import csv
import io
import logging
from dataclasses import dataclass, field

from app.db.tcgplayer_db import (
    _natural_sort_key,
    get_available_locations,
    mark_sold_bulk,
)

logger = logging.getLogger(__name__)


@dataclass
class OrderBreakdown:
    order_id: str
    quantity: int


@dataclass
class PullSheetItem:
    product_name: str
    sku_id: str
    condition: str
    card_number: str
    set_name: str
    rarity: str
    quantity: int
    orders: list[OrderBreakdown] = field(default_factory=list)


@dataclass
class ParsedPullSheet:
    items: list[PullSheetItem]
    order_ids: list[str]


def parse_pullsheet(csv_content: str) -> ParsedPullSheet:
    """Parse a TCGPlayer pull sheet CSV into structured data."""
    reader = csv.DictReader(io.StringIO(csv_content))
    items: list[PullSheetItem] = []
    order_ids: list[str] = []

    for row in reader:
        product_line = row.get("Product Line", "")

        # Detect footer row: "Orders Contained in Pull Sheet:"
        if product_line.startswith("Orders Contained"):
            # Second column has pipe-delimited order IDs
            raw = row.get("Product Name", "")
            if not raw:
                # Might be in the raw line after the comma
                values = list(row.values())
                raw = values[1] if len(values) > 1 else ""
            order_ids = [oid.strip() for oid in raw.split("|") if oid.strip()]
            continue

        sku_id = row.get("SkuId", "").strip()
        if not sku_id:
            continue

        # Parse order quantity breakdown: "OrderID:Qty | OrderID:Qty"
        orders: list[OrderBreakdown] = []
        order_qty_raw = row.get("Order Quantity", "")
        if order_qty_raw:
            for part in order_qty_raw.split("|"):
                part = part.strip()
                if ":" in part:
                    oid, qty_str = part.rsplit(":", 1)
                    try:
                        orders.append(
                            OrderBreakdown(
                                order_id=oid.strip(),
                                quantity=int(qty_str.strip()),
                            )
                        )
                    except ValueError:
                        logger.warning("Bad order quantity entry: %s", part)

        try:
            quantity = int(row.get("Quantity", "0"))
        except ValueError:
            quantity = 0

        items.append(
            PullSheetItem(
                product_name=row.get("Product Name", ""),
                sku_id=sku_id,
                condition=row.get("Condition", ""),
                card_number=row.get("Number", ""),
                set_name=row.get("Set", ""),
                rarity=row.get("Rarity", ""),
                quantity=quantity,
                orders=orders,
            )
        )

    return ParsedPullSheet(items=items, order_ids=order_ids)


def process_pullsheet(parsed: ParsedPullSheet) -> dict:
    """Match pull sheet items against local inventory and mark as sold.

    Returns results with storage locations for each card so the user
    knows where to pull from.
    """
    result_items = []
    total_matched = 0
    total_unmatched = 0
    sold_storage_locations: list[str] = []
    # Collected across all items and written in one transaction at the end — a
    # per-card mark_sold opened a fresh connection + commit per card.
    sold_assignments: list[tuple[int, str]] = []

    for item in parsed.items:
        # Find available inventory rows for this SKU
        available = get_available_locations(item.sku_id, item.quantity)

        storage_locations = [loc["storage_location"] for loc in available]
        matched_count = len(available)

        # Mark each matched location as sold, distributing across orders
        sold_count = 0
        remaining_locs = list(available)

        for order in item.orders:
            for _ in range(order.quantity):
                if not remaining_locs:
                    break
                loc = remaining_locs.pop(0)
                sold_assignments.append((loc["id"], order.order_id))
                sold_count += 1
                if loc.get("storage_location"):
                    sold_storage_locations.append(loc["storage_location"])

        if matched_count > 0:
            total_matched += 1
            status = "matched"
        else:
            total_unmatched += 1
            status = "unmatched"

        result_items.append(
            {
                "product_name": item.product_name,
                "sku_id": item.sku_id,
                "condition": item.condition,
                "card_number": item.card_number,
                "set_name": item.set_name,
                "quantity": item.quantity,
                "storage_locations": storage_locations,
                "matched_count": matched_count,
                "sold_count": sold_count,
                "orders": [{"order_id": o.order_id, "qty": o.quantity} for o in item.orders],
                "status": status,
            }
        )

    # One transaction for every card sold in this pull sheet.
    mark_sold_bulk(sold_assignments)

    result_items.sort(
        key=lambda x: (0, _natural_sort_key(x["storage_locations"][0])) if x["storage_locations"] else (1,)
    )

    return {
        "orders_processed": len(parsed.order_ids),
        "items": result_items,
        "total_matched": total_matched,
        "total_unmatched": total_unmatched,
        # Physical cards that sold on TCGplayer this import — the oversell guard
        # fans these out to take them down on eBay (and any other channel).
        "sold_storage_locations": sold_storage_locations,
    }
