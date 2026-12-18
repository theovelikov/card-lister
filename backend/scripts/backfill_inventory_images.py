#!/usr/bin/env python3
"""Fill blank ``inventory.image_url`` from the eBay listing cache.

Rows published before the publish path stored the picture (and rows created by
any other path that skipped it) carry an empty ``image_url``. Everything that
reads the inventory row directly — the pull sheet most visibly — then prints the
card with no thumbnail. The cache still holds the picture for every listing that
is live, so one pass over it repairs the backlog.

Rows whose listing has already left the cache (ended, sold out) cannot be
repaired from here; they are reported, not touched.

    python scripts/backfill_inventory_images.py            # dry run
    python scripts/backfill_inventory_images.py --apply
    python scripts/backfill_inventory_images.py --env production --apply

Reads only. The eBay env defaults to whatever ``EBAY_USE_SANDBOX`` says, which
on the CLI is sandbox while the running app is production — pass ``--env`` to
pick the cache deliberately.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import DATA_DIR
from app.db.inventory_db import backfill_image_urls, get_inventory_db


def _load_cache_images(env: str | None) -> dict[str, str]:
    if env:
        path = DATA_DIR / f"ebay_inventory_cache_{env}.json"
        if not path.exists():
            raise SystemExit(f"No cache file at {path}")
        data = json.loads(path.read_text())
    else:
        from app.services.ebay_inventory_cache import load_cache

        data = load_cache()
        if not data:
            raise SystemExit("No eBay cache loaded — pass --env production/sandbox")
    images: dict[str, str] = {}
    for item in data.get("items", []):
        item_id, url = item.get("item_id"), item.get("image_url", "")
        if item_id and url:
            images[item_id] = url
    return images


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the fills (default: dry run)")
    parser.add_argument("--env", choices=["production", "sandbox"], help="which cache file to read")
    args = parser.parse_args()

    images = _load_cache_images(args.env)
    print(f"Cache: {len(images)} listings with a picture")

    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT ebay_item_id, status FROM inventory WHERE image_url IS NULL OR image_url = ''"
        ).fetchall()

    fixable = {r["ebay_item_id"] for r in rows if images.get(r["ebay_item_id"])}
    unfixable = [r for r in rows if r["ebay_item_id"] not in images]
    print(f"Blank rows: {len(rows)}")
    print(
        f"  fillable from cache: {sum(1 for r in rows if r['ebay_item_id'] in fixable)} rows / {len(fixable)} listings"
    )
    print(f"  listing not in cache (ended/sold out): {len(unfixable)} rows")

    if not args.apply:
        print("\nDry run — re-run with --apply to write.")
        return

    updated = backfill_image_urls({iid: images[iid] for iid in fixable})
    print(f"\nUpdated {updated} rows.")


if __name__ == "__main__":
    main()
