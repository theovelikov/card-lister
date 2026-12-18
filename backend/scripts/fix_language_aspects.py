"""Backfill the eBay ``Language`` item specific on non-English listings.

``build_aspects`` hardcoded ``Language: English`` for every Pokemon card, so
Japanese and Chinese listings went live telling eBay they're English — buyers
filtering by Language never see them. The build-time bug is fixed; this
repairs the listings that were published while it was live.

Targets come from the inventory DB's ``language`` column (available rows with
an ebay_item_id), unioned with cache items whose title carries the ``[JPN]``
tag but whose Language aspect isn't Japanese (covers listings with no
inventory rows). Rows that disagree on language for one item are skipped.

ReviseItem replaces the entire ItemSpecifics block, so we resend the full
cached aspect dict with only Language corrected, preserving Artist/Rarity/etc.

Usage (from backend/):
    python -m scripts.fix_language_aspects                 # dry-run, all
    python -m scripts.fix_language_aspects --apply 206000000102
    python -m scripts.fix_language_aspects --apply --all
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import load_persisted_settings, settings

load_persisted_settings()

from app.db.inventory_db import get_inventory_db
from app.services.ebay_export import _ebay_language_name
from app.services.ebay_inventory_cache import load_cache, sellable_items
from app.services.ebay_trading_api import revise_listing


def _languages_by_item() -> dict[str, str]:
    """ebay_item_id -> language code from available inventory rows.

    An item whose rows disagree on language is reported and skipped — a wrong
    Language push is worse than leaving it for manual review.
    """
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT DISTINCT ebay_item_id, language FROM inventory WHERE status = 'available' AND ebay_item_id != ''",
        ).fetchall()
    langs: dict[str, set[str]] = {}
    for r in rows:
        langs.setdefault(r["ebay_item_id"], set()).add((r["language"] or "en").strip() or "en")
    result: dict[str, str] = {}
    for item_id, values in langs.items():
        if len(values) > 1:
            print(f"  SKIP {item_id}: inventory rows disagree on language {sorted(values)}")
            continue
        result[item_id] = next(iter(values))
    return result


def _planned() -> list[dict]:
    cached = load_cache() or {}
    items = sellable_items(cached)
    langs = _languages_by_item()

    plan = []
    for item in items:
        item_id = item.get("item_id", "")
        if not item_id:
            continue
        lang = langs.get(item_id, "")
        if not lang and "[JPN]" in (item.get("title") or ""):
            lang = "ja"  # no inventory rows, but the title tag is unambiguous
        if not lang or lang == "en":
            continue
        expected = _ebay_language_name(lang)
        current = dict(item.get("aspects") or {})
        if (current.get("Language") or "").strip() == expected:
            continue
        plan.append(
            {
                "item_id": item_id,
                "title": item.get("title", ""),
                "corrected": {**current, "Language": expected},
                "diff": {"Language": (current.get("Language"), expected)},
            }
        )
    return plan


async def main() -> None:
    apply = "--apply" in sys.argv
    do_all = "--all" in sys.argv
    targets = [a for a in sys.argv[1:] if not a.startswith("--")]

    print(f"[ebay] use_sandbox={settings.ebay_use_sandbox}")
    plan = _planned()
    if targets and not do_all:
        plan = [p for p in plan if p["item_id"] in targets]
    if not plan:
        print("Nothing to do.")
        return

    for p in plan:
        old, new = p["diff"]["Language"]
        print(f"{p['item_id']}  Language: {old!r} -> {new!r}  {p['title']}")
    print(f"\n{len(plan)} listing(s) to revise.")

    if not apply:
        print("Dry run. Re-run with --apply <item_id> (or --apply --all) to push to eBay.")
        return

    ok = err = 0
    for p in plan:
        try:
            result = await revise_listing(p["item_id"], item_specifics=p["corrected"])
            if result.get("status") == "revised":
                ok += 1
                print(f"  OK {p['item_id']} (changed={result.get('changed')})")
            else:
                err += 1
                print(f"  ERR {p['item_id']} — {result.get('error', 'unknown')}")
        except Exception as e:
            err += 1
            print(f"  ERR {p['item_id']} — {e}")
    print(f"\nDone: {ok} revised, {err} errors.")


if __name__ == "__main__":
    asyncio.run(main())
