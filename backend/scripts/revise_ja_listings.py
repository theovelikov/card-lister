"""Revise Japanese eBay listings: add [JPN] tag and translate JP set names to English.

Usage:
    # Dry run (preview changes):
    python scripts/revise_ja_listings.py

    # Actually submit to eBay:
    python scripts/revise_ja_listings.py --execute
"""

import asyncio
import sqlite3
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

# Load persisted eBay mode (sandbox vs production) — must happen before any imports
from app.config import load_persisted_settings

load_persisted_settings()

INV_DB = BACKEND_DIR / "data" / "inventory.db"
CARDS_DB = BACKEND_DIR / "app" / "db" / "cards.db"

# Manual mapping for JA-only sets not in the EN cards DB
JP_TO_EN_SET_NAME = {
    "バトルリージョン": "Battle Region",
    "スターバース": "Star Birth",
    "ポケモンカード151": "Pokemon Card 151",
    "クリムゾンヘイズ": "Crimson Haze",
    "スノーハザード": "Snow Hazard",
    "楽園ドラゴーナ": "Paradise Dragona",
    "テラスタルフェスex": "Terastal Fest ex",
    "超電ブレイカー": "Super Electric Breaker",
    "レイジングサーフ": "Raging Surf",
}


def _has_japanese_chars(text: str) -> bool:
    return any(ord(c) > 0x3000 for c in text)


def _translate_set_name(set_name: str) -> str:
    """Translate a Japanese set name to English."""
    if set_name in JP_TO_EN_SET_NAME:
        return JP_TO_EN_SET_NAME[set_name]
    return set_name


def _build_new_title(old_title: str, set_name: str) -> str:
    """Build a revised title: translate JP chars, ensure [JPN] tag, cap at 80."""
    title = old_title

    # Replace Japanese set name with English in the title if present
    if _has_japanese_chars(set_name):
        en_set = _translate_set_name(set_name)
        title = title.replace(set_name, en_set)

    # Also replace any remaining Japanese characters in the title
    # (card names should already be English from name_en backfill)

    # Strip any remaining non-ASCII (safety net)
    import unicodedata

    normalized = unicodedata.normalize("NFKD", title)
    title = normalized.encode("ascii", "ignore").decode("ascii")
    title = " ".join(title.split()).strip()

    # Add [JPN] if not already present
    if "JPN" not in title and "Japanese" not in title.lower():
        title = f"{title} [JPN]"

    # Cap at 80 chars (eBay limit)
    if len(title) > 80:
        title = title[:77].rsplit(" ", 1)[0] + "..."

    return title


def get_japanese_listings() -> list[dict]:
    """Find all Japanese listings in the local inventory DB."""
    # Get JA set names from cards DB
    ja_set_names = set()
    if CARDS_DB.exists():
        conn = sqlite3.connect(str(CARDS_DB))
        conn.row_factory = sqlite3.Row
        for r in conn.execute("SELECT DISTINCT set_name FROM cards WHERE language = 'ja'").fetchall():
            ja_set_names.add(r["set_name"])
        conn.close()

    # Get inventory items
    conn = sqlite3.connect(str(INV_DB))
    conn.row_factory = sqlite3.Row
    rows = conn.execute("""
        SELECT ebay_item_id, title, set_name, card_name, card_number, condition, finish, status
        FROM inventory
        WHERE ebay_item_id IS NOT NULL
        ORDER BY set_name
    """).fetchall()
    conn.close()

    japanese = []
    for r in rows:
        sn = r["set_name"] or ""
        is_ja = sn in ja_set_names or _has_japanese_chars(sn)
        if is_ja:
            japanese.append(dict(r))
    return japanese


def compile_revisions(listings: list[dict]) -> list[dict]:
    """Build a list of title revisions needed."""
    # Deduplicate by ebay_item_id (multiple inventory rows can share one listing)
    seen = {}
    for item in listings:
        eid = item["ebay_item_id"]
        if eid not in seen:
            seen[eid] = item

    revisions = []
    for eid, item in sorted(seen.items()):
        old_title = item["title"] or ""
        set_name = item["set_name"] or ""
        new_title = _build_new_title(old_title, set_name)

        if new_title != old_title:
            revisions.append(
                {
                    "ebay_item_id": eid,
                    "old_title": old_title,
                    "new_title": new_title,
                    "set_name": set_name,
                    "en_set_name": _translate_set_name(set_name),
                    "status": item["status"],
                }
            )
    return revisions


async def _revise_inventory_item_with_language(
    client,
    token: str,
    item_id: str,
    new_title: str,
) -> dict:
    """Update an Inventory-API-managed listing: set title + Language=Japanese aspect."""
    from urllib.parse import quote

    from app.services.ebay_constants import base_url as inv_base_url
    from app.services.ebay_constants import headers as inv_headers
    from app.services.ebay_inventory_cache import load_cache

    # Find SKU from cache
    cached = load_cache()
    sku = None
    if cached:
        for item in cached.get("items", []):
            if item.get("item_id") == item_id:
                sku = item.get("sku")
                break
    if not sku:
        from app.db.inventory_db import get_available_location

        loc = get_available_location(item_id)
        if loc:
            sku = loc.get("storage_location")
    if not sku:
        return {"item_id": item_id, "status": "error", "error": "SKU not found"}

    # GET current inventory item
    get_resp = await client.get(
        f"{inv_base_url()}/sell/inventory/v1/inventory_item/{quote(sku, safe='')}",
        headers=inv_headers(token),
        timeout=15.0,
    )
    if get_resp.status_code != 200:
        return {"item_id": item_id, "status": "error", "error": f"GET failed: {get_resp.status_code}"}

    item_data = get_resp.json()

    # Strip fields eBay rejects on PUT
    item_data.pop("packageWeightAndSize", None)
    product = item_data.get("product")
    if isinstance(product, dict):
        for catalog_field in ("epid", "isbn", "upc", "ean"):
            product.pop(catalog_field, None)

    # Update title
    item_data.setdefault("product", {})["title"] = new_title

    # Update Language aspect
    aspects = item_data.get("product", {}).get("aspects", {})
    aspects["Language"] = ["Japanese"]
    item_data["product"]["aspects"] = aspects

    # PUT back
    put_resp = await client.put(
        f"{inv_base_url()}/sell/inventory/v1/inventory_item/{quote(sku, safe='')}",
        headers=inv_headers(token),
        json=item_data,
        timeout=15.0,
    )
    if put_resp.status_code in (200, 201, 204):
        return {"item_id": item_id, "status": "revised"}
    return {"item_id": item_id, "status": "error", "error": f"PUT failed: {put_resp.status_code} {put_resp.text[:200]}"}


async def execute_revisions(revisions: list[dict]) -> None:
    """Submit title + language revisions to eBay.

    Strategy: try Trading API ReviseItem first (title + ItemSpecifics).
    If blocked for Inventory-API-managed items, fall back to Inventory API
    for the title and set Language via product aspects.
    """
    import httpx

    from app.services.ebay_auth import get_user_token
    from app.services.ebay_trading_api import (
        INVENTORY_ITEM_ERROR,
        revise_item,
    )

    token = await get_user_token()
    if not token:
        print("ERROR: Not connected to eBay. Please connect in Settings first.")
        return

    async with httpx.AsyncClient() as client:
        success = 0
        errors = 0
        skipped = 0

        for i, rev in enumerate(revisions):
            if rev["status"] != "available":
                print(f"  [{i + 1}/{len(revisions)}] SKIP (status={rev['status']}): {rev['ebay_item_id']}")
                skipped += 1
                continue

            item_id = rev["ebay_item_id"]

            # Try Trading API first (supports title + ItemSpecifics in one call)
            result = await revise_item(
                client,
                token,
                item_id,
                title=rev["new_title"],
                item_specifics={
                    "Language": "Japanese",
                    "Game": "Pokemon",
                },
            )

            if result["status"] == "revised":
                print(f"  [{i + 1}/{len(revisions)}] OK (Trading): {item_id}")
                success += 1
            elif INVENTORY_ITEM_ERROR in result.get("error", "").lower():
                # Inventory-API-managed: use Inventory API to update title + Language aspect
                inv_result = await _revise_inventory_item_with_language(
                    client,
                    token,
                    item_id,
                    rev["new_title"],
                )
                if inv_result["status"] == "revised":
                    print(f"  [{i + 1}/{len(revisions)}] OK (Inventory API): {item_id}")
                    success += 1
                else:
                    print(f"  [{i + 1}/{len(revisions)}] FAIL: {item_id}  error={inv_result.get('error', '?')}")
                    errors += 1
            else:
                print(f"  [{i + 1}/{len(revisions)}] FAIL: {item_id}  error={result.get('error', '?')}")
                errors += 1

            # Small delay to avoid rate limiting
            if (i + 1) % 20 == 0:
                await asyncio.sleep(1)

        print(f"\nDone: {success} revised, {errors} errors, {skipped} skipped (not available)")


def main():
    execute = "--execute" in sys.argv

    print("Scanning inventory for Japanese eBay listings...")
    listings = get_japanese_listings()
    print(f"Found {len(listings)} Japanese inventory rows")

    revisions = compile_revisions(listings)
    print(f"Need to revise {len(revisions)} unique eBay listings\n")

    if not revisions:
        print("Nothing to do.")
        return

    print(f"{'OLD TITLE':<60s} → {'NEW TITLE':<60s}")
    print("-" * 125)
    for rev in revisions:
        old = rev["old_title"][:57] + "..." if len(rev["old_title"]) > 60 else rev["old_title"]
        new = rev["new_title"][:57] + "..." if len(rev["new_title"]) > 60 else rev["new_title"]
        print(f"{old:<60s} → {new:<60s}  [{rev['status']}]")

    print(f"\nTotal: {len(revisions)} listings to revise")

    if not execute:
        print("\nDRY RUN — no changes made. Run with --execute to submit to eBay.")
    else:
        print("\nSubmitting revisions to eBay...")
        asyncio.run(execute_revisions(revisions))


if __name__ == "__main__":
    main()
