#!/usr/bin/env python3
"""Audit active eBay listings for uncombined duplicates and near-duplicates.

The Combine Duplicates tab hides itself when the group count is 0, so a matcher
blind spot and "no work to do" look identical from the UI. This script always
reports every class, so a zero is never ambiguous:

  COMBINABLE        same card, same finish, same condition, same language.
                    Safe to merge into one multi-quantity listing.
  CONDITION VARIANT same card and finish, split only by the grade in the title
                    (NM/LP/MP). Report only — card grade stays per-listing.
  FINISH VARIANT    same card, different finish (Reverse / Poke Ball / Cosmos).
                    Physically different cards; never merge.
  LANG/YEAR VARIANT same card, different language or print year. Never merge.

Only COMBINABLE is actionable. The other classes exist to make the size of the
non-actionable population visible next to the store's listing cap.

Usage:
    cd backend && python -m scripts.audit_duplicate_listings
    cd backend && python -m scripts.audit_duplicate_listings --json out.json
    cd backend && python -m scripts.audit_duplicate_listings --apply --production

Read-only by default: it never contacts eBay without --apply, and --apply
requires --production because the CLI otherwise defaults to sandbox while the
running app is pointed at production.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import load_persisted_settings
from app.db.inventory_db.queries import identity_by_listing
from app.services.ebay_cache_analysis import (
    _identity_key,
    _merge_compatible_identity_groups,
    _printing_key,
    _resolve_condition,
    _resolve_finish,
    _resolve_language,
    _trusted_inventory_entry,
)
from app.services.ebay_inventory_cache.active_set import load_active_ids
from app.services.ebay_inventory_cache.fetch import sellable_items
from app.services.ebay_inventory_cache.store import load_cache
from app.services.inventory_service import build_combinable_groups

# eBay's free-listing allotment for the store tier. Only used to print headroom.
LISTING_CAP = 11000


def _game(item: dict) -> str:
    return ((item.get("aspects") or {}).get("Game") or "").strip().lower()


def classify_near_duplicates(items: list[dict], claimed: set[str]) -> dict[str, list[list[dict]]]:
    """Bucket listings by card identity, then label why each bucket stayed split.

    Mirrors ``find_fuzzy_duplicates``' tier-1 keying so the counts line up with
    what the matcher saw, but keeps the sub-groups it discards so the caller can
    report them.

    ``claimed`` holds the listings the matcher already put in a combinable
    group. Keep them for comparisons with unclaimed members so A/B/C splits
    remain visible; skip buckets whose members are all claimed.
    """
    inv = identity_by_listing()
    identity_groups: dict[str, list[tuple[dict, str]]] = defaultdict(list)
    id_source: dict[str, str] = {}
    disputed: list[dict] = []
    for item in items:
        key, source = _identity_key(item, inv.get(str(item.get("item_id") or "")))
        id_source[item.get("item_id", "")] = source
        if source == "disputed":
            disputed.append(item)
            continue
        if key:
            identity_groups[key].append((item, source))

    def resolved(item: dict) -> tuple[str, str]:
        iid = item.get("item_id", "")
        entry = _trusted_inventory_entry(item, inv.get(str(iid)), id_source.get(iid, ""))
        finish, _, _ = _resolve_finish(item, entry)
        cond, _, _ = _resolve_condition(item, entry)
        return finish, cond

    # Each disputed listing is its own entry: the stocked rows and the title
    # disagree about which card it holds, so it is never safe to combine until
    # a human resolves it.
    classes: dict[str, list[list[dict]]] = defaultdict(list)
    classes["disputed_identity"] = [[it] for it in disputed]
    for members in _merge_compatible_identity_groups(identity_groups).values():
        if len(members) < 2:
            continue
        group = [it for it, _ in members]
        if all(it.get("item_id") in claimed for it in group):
            continue
        # A card that is not even the same game is a matcher leak, not a
        # duplicate — an absent card makes the identity key reach across games.
        if len({_game(it) for it in group}) > 1:
            classes["cross_game"].append(group)
            continue
        if any(
            _resolve_language(it, inv.get(str(it.get("item_id", "")))) in ("unknown", "conflicting")
            or any(
                resolver(
                    it,
                    _trusted_inventory_entry(
                        it, inv.get(str(it.get("item_id", ""))), id_source.get(it.get("item_id"), "")
                    ),
                )[2]
                for resolver in (_resolve_finish, _resolve_condition)
            )
            for it in group
        ):
            classes["needs_review"].append(group)
            continue
        axes = {
            "finish": {resolved(it)[0] for it in group},
            "condition": {resolved(it)[1] for it in group},
            "lang": {_resolve_language(it, inv.get(str(it.get("item_id", "")))) for it in group},
            "year": {_printing_key(it) for it in group},
        }
        varying = {name for name, values in axes.items() if len(values) > 1}
        if not varying:
            classes["identical"].append(group)
        elif varying == {"condition"}:
            classes["condition_variant"].append(group)
        elif varying <= {"lang", "year"}:
            classes["lang_year_variant"].append(group)
        else:
            classes["finish_variant"].append(group)
    return classes


def _excess(groups: list[list[dict]]) -> int:
    """Listings that would be freed if each group collapsed to one listing."""
    return sum(len(g) - 1 for g in groups)


def report(cached: dict, active_ids: set[str]) -> dict:
    items = sellable_items(cached)
    combinable = build_combinable_groups(cached)

    groups = [
        *({"kind": "exact", "primary": g["primary"], "duplicates": g["duplicates"]} for g in combinable["groups"]),
        *(
            {
                "kind": "fuzzy",
                "match_type": g["match_type"],
                "confidence": g["confidence"],
                "primary": g["primary"],
                "duplicates": g["duplicates"],
            }
            for g in combinable["fuzzy_groups"]
        ),
    ]
    freed = sum(len(g["duplicates"]) for g in groups)
    claimed = {g["primary"]["item_id"] for g in groups} | {d["item_id"] for g in groups for d in g["duplicates"]}
    classes = classify_near_duplicates(items, claimed)

    print(f"Active listings: {len(items)}  (eBay oracle: {len(active_ids)})")
    print(f"Cap headroom:    {LISTING_CAP - len(items)} of {LISTING_CAP}\n")

    print(f"COMBINABLE          {len(groups):>5} groups  {freed:>5} listings freed")
    for label, key in (
        ("CONDITION VARIANT", "condition_variant"),
        ("FINISH VARIANT", "finish_variant"),
        ("LANG/YEAR VARIANT", "lang_year_variant"),
    ):
        found = classes.get(key, [])
        print(f"{label:<20}{len(found):>5} groups  {_excess(found):>5} listings  (not actionable)")
    for key, warning in (
        ("needs_review", "UNKNOWN OR CONFLICTING METADATA"),
        ("cross_game", "CROSS-GAME LEAK"),
        ("identical", "IDENTICAL, UNGROUPED"),
        ("disputed_identity", "DISPUTED IDENTITY — stocked rows contradict the title"),
    ):
        found = classes.get(key, [])
        if found:
            note = "held out of combining" if key == "disputed_identity" else "the matcher should have caught these"
            print(f"\n!! {warning}: {len(found)} group(s) — {note}")
            for group in found:
                for it in group:
                    print(f"     {it.get('item_id')}  {it.get('title', '')[:70]}")

    if groups:
        print("\nCombinable groups:")
        for g in groups:
            tag = g["kind"] if g["kind"] == "exact" else f"{g['match_type']}/{g['confidence']}"
            print(f"  --- {tag}")
            p = g["primary"]
            print(f"    KEEP {p['item_id']}  ${p['price']:<7} q{p['quantity']:<4} {p['title'][:64]}")
            for d in g["duplicates"]:
                print(f"    END  {d['item_id']}  ${d['price']:<7} q{d['quantity']:<4} {d['title'][:64]}")

    return {
        "active_listings": len(items),
        "cap_headroom": LISTING_CAP - len(items),
        "listings_freed": freed,
        "combinable": groups,
        "class_counts": {
            key: {"groups": len(found), "excess_listings": _excess(found)} for key, found in classes.items()
        },
    }


async def apply(groups: list[dict], cached: dict) -> None:
    """Run each combine through the same flow the Combine Duplicates tab uses."""
    from app.services.inventory_service import combine_listings_flow

    for g in groups:
        primary = g["primary"]["item_id"]
        dups = [d["item_id"] for d in g["duplicates"]]
        result = await combine_listings_flow(primary, dups, cached)
        if result.get("error") or result.get("errors"):
            print(f"  FAILED {primary}: {result.get('error') or result.get('errors')}")
        else:
            print(f"  combined {primary} <- {', '.join(dups)}  qty={result.get('new_quantity')}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", metavar="PATH", help="write the full manifest to PATH")
    parser.add_argument("--apply", action="store_true", help="combine the COMBINABLE groups on eBay")
    parser.add_argument("--production", action="store_true", help="required with --apply")
    args = parser.parse_args()

    # The CLI defaults to sandbox while the running app is pointed at
    # production, so without this every path below — cache file, oracle file,
    # eBay calls — would silently address the wrong environment.
    load_persisted_settings()

    cached = load_cache()
    if not cached or not cached.get("items"):
        print("No inventory cache — run a sync first.", file=sys.stderr)
        return 1

    # The cache alone can't prove a listing is gone: GetSellerList drops live
    # listings at scale. Without the oracle we don't know what's active, and an
    # audit that guesses would propose ending healthy listings.
    active_ids = load_active_ids()
    if active_ids is None:
        print(
            "Active-listing oracle missing or stale — refusing to audit.\nRefresh it with a full inventory sync first.",
            file=sys.stderr,
        )
        return 1

    result = report(cached, active_ids)

    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=2))
        print(f"\nWrote {args.json}")

    if args.apply:
        if not args.production:
            print("\n--apply requires --production (the CLI defaults to sandbox).", file=sys.stderr)
            return 1
        if not result["combinable"]:
            print("\nNothing to combine.")
            return 0
        print(f"\nCombining {len(result['combinable'])} group(s)...")
        asyncio.run(apply(result["combinable"], cached))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
