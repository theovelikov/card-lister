#!/usr/bin/env python3
"""Repair ``Finish`` item specifics that swallowed a card number or a stray word.

The aspects cache holds 99 finishes shaped ``"38 Normal"``, ``"011 Reverse
Holo"`` or ``"Cosmos Holo Holo"`` — a collector number or a duplicated word that
leaked in when the aspect was built from a title. ``Finish`` is a real eBay item
specific, so those strings are on the live listings, where they read as a
nonsense variant to buyers and to eBay's own faceted search.

Pricing already works around them (``finish_to_variant_key`` strips the leading
number and collapses a doubled Holo), which is why this went unnoticed for so
long — and why that same normalizer is the right definition of the repair. The
number is not lost either: it belongs in ``Card Number``, which these listings
already carry.

    python scripts/fix_malformed_finish_aspects.py                 # dry run
    python scripts/fix_malformed_finish_aspects.py --apply         # rewrite the cache
    python scripts/fix_malformed_finish_aspects.py --apply --push  # + revise eBay

Without ``--push`` this only corrects the local aspects cache, so the next full
sync stops re-importing the bad value; the live listing keeps it until a revise
carries the fix over.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.ebay_inventory_cache.enrich import _load_aspects_cache, _save_aspects_cache


def clean_finish(raw: str, card_number: str) -> str | None:
    """The corrected finish, or ``None`` when *raw* is already fine.

    Two repairs, both provable rather than guessed:

    * a leading number that **matches this card's own collector number** — that
      is the leak, so ``"38 Normal"`` on card 38 becomes ``"Normal"``. A leading
      number that is something else is left alone: ``"2022 Copyright Date Holo"``
      is a genuine variant descriptor, and dropping the year would destroy the
      only thing that distinguishes it.
    * a word repeated back to back (``"Cosmos Holo Holo"``), which no real finish
      spelling contains.
    """
    out = raw.strip()
    lead = re.match(r"^(\d+)\s+", out)
    if lead and card_number.strip():
        head = card_number.strip().split("/")[0].strip()
        if head.isdigit() and int(lead.group(1)) == int(head):
            out = out[lead.end() :]
    out = re.sub(r"\b(\w+)(\s+\1\b)+", r"\1", out)
    return out if out and out != raw.strip() else None


def find_malformed(aspects_by_slot: dict[str, dict[str, str]]) -> list[tuple[str, str, str]]:
    """``(storage_location, current_finish, corrected_finish)`` for every bad row."""
    out = []
    for slot, aspects in aspects_by_slot.items():
        if not isinstance(aspects, dict):
            continue
        raw = aspects.get("Finish") or ""
        fixed = clean_finish(raw, aspects.get("Card Number") or "") if raw else None
        if fixed:
            out.append((slot, raw, fixed))
    return sorted(out)


async def _push(slots: list[tuple[str, str, str]], aspects_by_slot: dict[str, dict[str, str]]) -> None:
    """Revise the corrected specifics onto the live listings."""
    from app.db.inventory_db import get_inventory_db
    from app.services.ebay_trading_api import revise_listing

    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT storage_location, ebay_item_id FROM inventory "
            "WHERE status = 'available' AND ebay_item_id IS NOT NULL AND ebay_item_id != ''"
        ).fetchall()
    item_by_slot = {r["storage_location"]: r["ebay_item_id"] for r in rows}

    for slot, _raw, fixed in slots:
        item_id = item_by_slot.get(slot)
        if not item_id:
            print(f"  skip {slot}: no live listing")
            continue
        result = await revise_listing(item_id, aspects={**aspects_by_slot[slot], "Finish": fixed})
        print(f"  {item_id} ({slot}): {result.get('status')}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="rewrite the aspects cache (default: dry run)")
    parser.add_argument("--push", action="store_true", help="also revise the corrected specifics onto eBay")
    args = parser.parse_args()

    aspects_by_slot = _load_aspects_cache()
    malformed = find_malformed(aspects_by_slot)
    if not malformed:
        print("No malformed Finish aspects found.")
        return

    print(f"{len(malformed)} malformed Finish aspect(s):")
    for slot, raw, fixed in malformed:
        print(f"  {slot:<28} {raw!r} -> {fixed!r}")

    if not args.apply:
        print("\nDry run — pass --apply to rewrite the cache.")
        return

    for slot, _raw, fixed in malformed:
        aspects_by_slot[slot]["Finish"] = fixed
    _save_aspects_cache(aspects_by_slot)
    print(f"\nRewrote {len(malformed)} finish(es) in the aspects cache.")

    if args.push:
        print("\nRevising listings on eBay:")
        asyncio.run(_push(malformed, aspects_by_slot))


if __name__ == "__main__":
    main()
