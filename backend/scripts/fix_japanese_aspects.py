"""Fix Japanese item specifics on eBay listings.

Finds all cached listings with Japanese characters in aspects,
matches them to cards in the DB, and pushes corrected English aspects.
"""

import asyncio
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import load_persisted_settings

load_persisted_settings()

from app.db import base
from app.services.ebay_export import build_aspects
from app.services.ebay_inventory_cache import load_cache
from app.services.ebay_trading_api import revise_listing

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "cards.db"

_JP_RE = re.compile(r"[　-鿿]")
_TITLE_NAME_RE = re.compile(r"^(.+?)\s*[-–—]\s*")
_POKEMON_NUM_RE = re.compile(r"^(?:Pokemon\s+)?(.+?)\s+\d{1,4}/\d{1,4}")


def _has_japanese(text: str) -> bool:
    return bool(_JP_RE.search(text))


def _get_connection():
    return base.connect(DB_PATH, create_parent=False)


def _extract_card_name_from_title(title: str) -> str | None:
    # Format: "CardName - ..."
    m = _TITLE_NAME_RE.match(title)
    if m:
        name = m.group(1).strip()
        name = re.sub(r"\s*\(.*?\)\s*", " ", name).strip()
        name = re.sub(r"\bPokemon\b\s*", "", name, flags=re.IGNORECASE).strip()
        if name and len(name) >= 2:
            return name

    # Format: "Pokemon CardName 041/106 SetName ..."
    m = _POKEMON_NUM_RE.match(title)
    if m:
        name = m.group(1).strip()
        name = re.sub(r"\bBasic\b\s*", "", name).strip()
        # Strip V/VSTAR/VMAX/ex suffixes for DB lookup
        name_clean = re.sub(r"\s+(?:V|VSTAR|VMAX|ex)\s*$", "", name, flags=re.IGNORECASE)
        if name_clean and len(name_clean) >= 2:
            return name, name_clean  # try full name first, stripped as fallback

    # Format: "CardName (stuff) SetCode SetName ..."
    m = re.match(r"^(.+?)\s*\(", title)
    if m:
        name = m.group(1).strip()
        name = re.sub(r"\bPokemon\b\s*", "", name, flags=re.IGNORECASE).strip()
        if name and len(name) >= 2:
            return name

    return None


def _try_match(conn: sqlite3.Connection, card_number: str, names: list[str]) -> dict | None:
    for name in names:
        for col in ("name_en", "name"):
            row = conn.execute(
                f"SELECT * FROM cards WHERE number = ? AND {col} = ?",
                (card_number, name),
            ).fetchone()
            if row:
                return dict(row)

    for name in names:
        for col in ("name_en", "name"):
            rows = conn.execute(
                f"SELECT * FROM cards WHERE number = ? AND {col} LIKE ?",
                (card_number, name + "%"),
            ).fetchall()
            if len(rows) == 1:
                return dict(rows[0])

    return None


def _match_item(item: dict, conn: sqlite3.Connection) -> dict | None:
    aspects = item.get("aspects", {})
    card_number = (aspects.get("Card Number") or "").strip()
    title = item.get("title", "")
    result = _extract_card_name_from_title(title)

    if not card_number or not result:
        return None

    if isinstance(result, tuple):
        names = [result[0], result[1]]
    else:
        names = [result]

    # Also try "Basic X" for energy cards
    extra = []
    for n in names:
        if "Energy" in n and not n.startswith("Basic "):
            extra.append("Basic " + n)
    names.extend(extra)

    return _try_match(conn, card_number, names)


def find_items_with_japanese_aspects():
    cached = load_cache()
    if not cached:
        return []

    results = []
    for item in cached.get("items", []):
        aspects = item.get("aspects", {})
        for v in aspects.values():
            if _has_japanese(str(v)):
                results.append(item)
                break
    return results


async def fix_all():
    items = find_items_with_japanese_aspects()
    print(f"Found {len(items)} items with Japanese aspects")

    if not items:
        return

    conn = _get_connection()
    to_fix = []

    for item in items:
        card_data = _match_item(item, conn)
        if not card_data:
            title = item.get("title", "")
            print(f"  SKIP (no match): {title[:60]}")
            continue

        from app.models.card import Card

        card = Card(
            id=card_data["id"],
            name=card_data["name"],
            name_en=card_data.get("name_en") or card_data["name"],
            number=card_data["number"],
            set_name=card_data["set_name"],
            set_id=card_data["set_id"],
            set_ptcgo_code=card_data.get("set_ptcgo_code") or "",
            set_series=card_data.get("set_series") or "",
            set_printed_total=card_data.get("set_printed_total"),
            rarity=card_data.get("rarity") or "",
            hp=card_data.get("hp") or "",
            types=json.loads(card_data["types"]) if card_data.get("types") else [],
            subtypes=json.loads(card_data["subtypes"]) if card_data.get("subtypes") else [],
            supertype=card_data.get("supertype") or "",
            artist=card_data.get("artist") or "",
            language=card_data.get("language") or "en",
        )

        aspects = item.get("aspects", {})
        finish = aspects.get("Finish", "Normal")
        sku = item.get("sku", "")
        new_aspects = build_aspects(card, finish, sku)
        flat = {k: v[0] for k, v in new_aspects.items() if v}

        if card.language and card.language != "en":
            flat["Language"] = "Japanese"

        to_fix.append(
            {
                "item_id": item["item_id"],
                "title": item.get("title", ""),
                "card": f"{card.display_name} ({card.display_set_name})",
                "specifics": flat,
            }
        )

    conn.close()

    print(f"\nMatched {len(to_fix)} / {len(items)} items")
    print()

    if "--dry-run" in sys.argv:
        for f in to_fix:
            print(f"  {f['title'][:50]}  →  {f['card']}")
            jp_keys = []
            old_aspects = next((i.get("aspects", {}) for i in items if i["item_id"] == f["item_id"]), {})
            for k in ("Card Name", "Set"):
                old = old_aspects.get(k, "")
                new = f["specifics"].get(k, "")
                if old != new:
                    jp_keys.append(f"    {k}: {old} → {new}")
            print("\n".join(jp_keys))
        print("\nDry run complete. Run without --dry-run to apply.")
        return

    applied = 0
    errors = 0
    for f in to_fix:
        try:
            result = await revise_listing(
                f["item_id"],
                item_specifics=f["specifics"],
            )
            if result["status"] == "revised":
                applied += 1
                print(f"  OK: {f['card']}")
            else:
                errors += 1
                print(f"  ERR: {f['card']} — {result.get('error', 'unknown')}")
        except Exception as e:
            errors += 1
            print(f"  ERR: {f['card']} — {e}")

    print(f"\nDone. Applied: {applied}, Errors: {errors}")


if __name__ == "__main__":
    asyncio.run(fix_all())
