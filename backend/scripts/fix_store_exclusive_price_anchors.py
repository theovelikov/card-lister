#!/usr/bin/env python3
"""Repoint base cards mis-anchored to a store-exclusive TCGPlayer product.

Some cards (e.g. SVP Pecharunt 129) exist on TCGPlayer as BOTH a normal promo
and a much pricier store exclusive ("Pecharunt - 129 (Pokemon Center
Exclusive)"). The first price-enrichment pass could anchor the base card's
``tcgplayer_url`` to the exclusive product, inflating its headline price 3-12x
(see _build_by_number / _store_exclusive_prefix in app/services/tcgcsv_api.py).

This script finds base cards (``variant IS NULL``) whose stored ``tcgplayer_url``
points at a store-exclusive product, and — only when a non-exclusive sibling of
the *same* card exists for the same number — repoints the URL to that normal
product and rebuilds the price via the app's own enrichment. After the
``_collision_name`` fix the refreshed entry resolves to the aggregated
by_number view, so the normal price becomes the headline while the exclusive is
retained as a selectable "Pokemon Center Holo" finish.

Only ``tcgplayer_url`` + price columns change (card ids are untouched), so no
session-reference remap is needed. Idempotent: a row already on the normal
product is left alone.

Usage:
    python -m scripts.fix_store_exclusive_price_anchors            # auto-detect
    python -m scripts.fix_store_exclusive_price_anchors svp
    python -m scripts.fix_store_exclusive_price_anchors --dry-run svp
"""

from __future__ import annotations

import argparse

from app.db.database import get_connection
from app.services.price_enrichment import refresh_card_price
from app.services.tcgcsv_api import (
    _collision_name,
    _store_exclusive_prefix,
    fetch_group_products,
    find_group_id,
    product_id_from_url,
)
from scripts.cardbuild.normalize import _normalize_card_number
from scripts.cardbuild.set_metadata import PRODUCTID_KEYED_SET_IDS


def _candidate_set_ids(conn) -> list[str]:
    """English sets with a base card whose URL looks store-exclusive.

    The LIKE is a coarse pre-filter (it also matches blister-exclusive set
    names); the authoritative check is _store_exclusive_prefix on the actual
    TCGCSV product name in fix_set(). productId-keyed catch-all sets are skipped
    — there a store-exclusive IS the genuine card, not a mis-anchor.
    """
    rows = conn.execute(
        "SELECT DISTINCT set_id FROM cards "
        "WHERE language = 'en' AND variant IS NULL AND tcgplayer_url LIKE '%xclusive%'"
    ).fetchall()
    return [r["set_id"] for r in rows if r["set_id"] not in PRODUCTID_KEYED_SET_IDS]


def _index_products(products: list[dict]) -> tuple[dict[int, dict], dict[int, str]]:
    """Return (productId -> product, productId -> normalized number)."""
    by_pid: dict[int, dict] = {}
    pid_to_number: dict[int, str] = {}
    for p in products:
        pid = p.get("productId")
        if pid is None:
            continue
        by_pid[pid] = p
        ext = {e["name"]: e.get("value", "") for e in p.get("extendedData", [])}
        raw = ext.get("Number")
        if raw:
            pid_to_number[pid] = _normalize_card_number(raw)
    return by_pid, pid_to_number


def _normal_sibling(by_pid: dict[int, dict], pid_to_number: dict[int, str], exclusive_pid: int) -> dict | None:
    """The non-exclusive product for the same card identity + number, if any."""
    exclusive = by_pid.get(exclusive_pid)
    if exclusive is None:
        return None
    number = pid_to_number.get(exclusive_pid)
    base = _collision_name(exclusive["name"])
    candidates = [
        p
        for pid, p in by_pid.items()
        if pid_to_number.get(pid) == number
        and not _store_exclusive_prefix(p.get("name", ""))
        and _collision_name(p.get("name", "")) == base
    ]
    # Prefer the plainest printing (no parenthetical), then lowest productId.
    candidates.sort(key=lambda p: ("(" in p.get("name", ""), p.get("productId", 0)))
    return candidates[0] if candidates else None


def fix_set(set_id: str, *, dry_run: bool) -> None:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT id, name, number, set_name, tcgplayer_url "
            "FROM cards WHERE set_id = ? AND language = 'en' AND variant IS NULL",
            (set_id,),
        ).fetchall()
        if not rows:
            print(f"[{set_id}] no base cards; skipping")
            return

        group_id = find_group_id(set_id, rows[0]["set_name"])
        if group_id is None:
            print(f"[{set_id}] no TCGCSV group mapping; skipping")
            return

        products = fetch_group_products(group_id)
        by_pid, pid_to_number = _index_products(products)

        to_refresh: list[str] = []
        fixed = skipped = 0
        for row in rows:
            stored_pid = product_id_from_url(row["tcgplayer_url"])
            if stored_pid is None:
                continue
            product = by_pid.get(int(stored_pid))
            if product is None or not _store_exclusive_prefix(product.get("name", "")):
                continue  # not anchored to a store-exclusive product

            sibling = _normal_sibling(by_pid, pid_to_number, int(stored_pid))
            if sibling is None:
                # Genuinely exclusive-only card (no normal sibling) — leave alone.
                skipped += 1
                continue

            print(
                f"[{set_id}] {row['id']} {row['name']} {row['number']}: "
                f"pid {stored_pid} ({product['name']}) -> {sibling['productId']} ({sibling['name']})"
                + ("  [dry-run]" if dry_run else "")
            )
            if not dry_run:
                conn.execute(
                    "UPDATE cards SET tcgplayer_url = ? WHERE id = ?",
                    (sibling.get("url", ""), row["id"]),
                )
                to_refresh.append(row["id"])
            fixed += 1

        if not dry_run:
            conn.commit()
    finally:
        conn.close()

    # Rebuild prices via the app's own enrichment (keys off the now-correct
    # productId; resolves to the aggregated by_number entry: normal headline,
    # exclusive retained as the "Pokemon Center Holo" finish).
    for card_id in to_refresh:
        try:
            pd = refresh_card_price(card_id)
            print(f"[{set_id}] {card_id}: price refreshed -> market {pd.get('market')}")
        except Exception as e:  # report and continue
            print(f"[{set_id}] {card_id}: price refresh failed: {e}")

    print(f"[{set_id}] done: {fixed} fixed, {skipped} exclusive-only skipped, {len(rows)} base cards scanned")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("set_ids", nargs="*", help="Set ids to repair (default: auto-detect from DB)")
    parser.add_argument("--dry-run", action="store_true", help="Report fixes without writing")
    args = parser.parse_args()

    set_ids = args.set_ids
    if not set_ids:
        conn = get_connection()
        try:
            set_ids = _candidate_set_ids(conn)
        finally:
            conn.close()
        print(f"Auto-detected sets with store-exclusive anchors: {set_ids or '(none)'}")

    for set_id in set_ids:
        fix_set(set_id, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
