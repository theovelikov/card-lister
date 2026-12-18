#!/usr/bin/env python3
"""Relink inventory rows from one eBay listing id to another.

Use when an eBay listing dies and is re-created by hand: the new listing has a
fresh item id, but the physical cards (and their storage slots) are unchanged.
This repoints the local inventory rows at the new id WITHOUT touching eBay — the
user manages the listing on eBay themselves.

It is a pure pointer change in inventory.db:
  - update_item_id(old, new): move every row off the old item id onto the new one.
  - unmark_listing_ended(new): restore rows the app had marked 'ended' when the
    old listing died (sold rows with an order_id stay 'sold'; the rest go back to
    'available').

After running, refresh the eBay inventory cache (inventory Sync button, or
fetch_and_cache_inventory) so the new live listing is tracked and the row stops
surfacing as an orphan.

Usage (from backend/):
    python -m scripts.relink_listing OLD_ITEM_ID NEW_ITEM_ID
"""

from __future__ import annotations

import argparse

from app.db.inventory_db import get_inventory_db, unmark_listing_ended, update_item_id


def _rows_for(item_id: str) -> list[dict]:
    with get_inventory_db() as conn:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT id, ebay_item_id, card_name, storage_location, status "
                "FROM inventory WHERE ebay_item_id = ? ORDER BY id",
                (item_id,),
            ).fetchall()
        ]


def _print_rows(label: str, rows: list[dict]) -> None:
    print(f"{label} ({len(rows)} row{'s' if len(rows) != 1 else ''}):")
    for r in rows:
        print(
            f"  id={r['id']}  item={r['ebay_item_id']}  "
            f"status={r['status']}  loc={r['storage_location']}  {r['card_name']}"
        )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("old_item_id", help="current eBay item id to move rows off of")
    ap.add_argument("new_item_id", help="new eBay item id to point rows at")
    args = ap.parse_args()

    before = _rows_for(args.old_item_id)
    if not before:
        print(f"No inventory rows on {args.old_item_id}; nothing to relink.")
        return
    _print_rows(f"BEFORE — on old {args.old_item_id}", before)

    moved = update_item_id(args.old_item_id, args.new_item_id)
    restored = unmark_listing_ended(args.new_item_id)
    print(f"\nMoved {moved} row(s) -> {args.new_item_id}; restored {restored} ended row(s) to available.")

    _print_rows(f"\nAFTER — on new {args.new_item_id}", _rows_for(args.new_item_id))
    leftover = _rows_for(args.old_item_id)
    if leftover:
        _print_rows(f"WARNING — still on old {args.old_item_id}", leftover)


if __name__ == "__main__":
    main()
