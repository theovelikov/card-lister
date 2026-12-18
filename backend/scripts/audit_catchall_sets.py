#!/usr/bin/env python3
"""Audit catch-all TCGCSV sets (ble, mcap, ...) for missing/corrupted cards.

For each set, fetch the TCGCSV products (ground truth) and compare against the
local DB, keyed by TCGPlayer productId (extracted from the product URL). Reports:
  - MISSING: numbered products on TCGCSV with no matching DB row
  - CORRUPT: DB rows whose stored tcgplayer_url productId disagrees with the
    product the row's number/name should map to (number-collision contamination)

Usage: cd backend && .venv/bin/python scripts/audit_catchall_sets.py [set_id ...]
"""

import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db.database import DB_PATH
from app.services.tcgcsv_api import fetch_group_products
from scripts.cardbuild.set_metadata import PRODUCTID_KEYED_SET_IDS
from scripts.fix_reprint_image_url_collisions import _group_id_for, find_productid_misalignments

PRODUCT_ID_RE = re.compile(r"/product/(\d+)")


def product_id_from_url(url: str | None) -> str | None:
    if not url:
        return None
    m = PRODUCT_ID_RE.search(url)
    return m.group(1) if m else None


def ext(product: dict) -> dict:
    return {e["name"]: e.get("value", "") for e in product.get("extendedData", [])}


def audit_set(set_id: str, conn: sqlite3.Connection) -> None:
    # _group_id_for resolves TCGCSV supplemental sets (ttbb/ttbb23/ttbb24, …)
    # too, not just the productId-keyed catch-all sets in SET_ID_TO_GROUP_ID.
    group_id = _group_id_for(set_id)
    if not group_id:
        print(f"{set_id}: no group id mapping")
        return
    products = fetch_group_products(group_id)
    # Ground truth: productId -> (name, number)
    gt: dict[str, dict] = {}
    for p in products:
        ed = ext(p)
        num = ed.get("Number")
        if not num:
            continue
        pid = str(p.get("productId"))
        gt[pid] = {"name": p.get("name", ""), "number": num, "url": p.get("url", "")}

    rows = conn.execute(
        "SELECT id, name, number, tcgplayer_url, image_url_large, phash FROM cards "
        "WHERE set_id = ? AND language = 'en'",
        (set_id,),
    ).fetchall()
    db_pids: dict[str, list] = {}
    for r in rows:
        pid = product_id_from_url(r["tcgplayer_url"])
        db_pids.setdefault(pid, []).append(r)

    present_pids = set(db_pids.keys())
    missing = [(pid, info) for pid, info in gt.items() if pid not in present_pids]

    # Corrupt: DB row whose url productId is NOT among ground-truth numbered
    # products (e.g. points to a different card), or duplicate pid assignments.
    corrupt = []
    for r in rows:
        pid = product_id_from_url(r["tcgplayer_url"])
        if pid is None:
            corrupt.append((r, "no_product_id_in_url"))
            continue
        gt_info = gt.get(pid)
        if gt_info is None:
            corrupt.append((r, "url_pid_not_in_set"))
            continue
        # Name sanity: does the DB row name appear in the product url slug?
        # Compare alpha-only so hyphenated/multi-word names ("Ho-Oh", "Cram-o-matic")
        # aren't false-flagged.
        slug = re.sub(r"[^a-z]", "", (r["tcgplayer_url"] or "").lower())
        first_word = re.sub(r"[^a-z]", "", (r["name"] or "").split()[0].lower()) if r["name"] else ""
        if first_word and len(first_word) >= 4 and first_word[:5] not in slug:
            corrupt.append((r, f"name/url mismatch (name={r['name']!r})"))

    # Stale: number-keyed rows in a productId-keyed set — shadow duplicates
    # left behind when something re-seeded after rebuild_catchall_sets.py
    # re-keyed the set (the ble/mcap/ppsc incident).
    stale = []
    if set_id in PRODUCTID_KEYED_SET_IDS:
        p_keyed_re = re.compile(rf"^{re.escape(set_id)}-p\d+$")
        stale = [r for r in rows if not p_keyed_re.match(r["id"])]

    print(f"\n{'=' * 70}\n{set_id} (group {group_id})")
    print(f"  TCGCSV numbered products: {len(gt)}")
    print(f"  DB rows:                  {len(rows)}")
    print(f"  Distinct DB product ids:  {len([p for p in present_pids if p])}")
    if set_id in PRODUCTID_KEYED_SET_IDS:
        print(f"  STALE number-keyed rows (should be 0): {len(stale)}")
        for r in stale[:20]:
            print(f"      - {r['id']:<16} {r['name'][:40]:<40} num={r['number']}")
        if len(stale) > 20:
            print(f"      ... and {len(stale) - 20} more")
    print(f"  MISSING (in TCGCSV, not in DB by productId): {len(missing)}")
    for pid, info in sorted(missing, key=lambda x: x[1]["number"]):
        print(f"      - {info['number']:<10} {info['name'][:55]:<55} pid={pid}")
    print(f"  CORRUPT DB rows: {len(corrupt)}")
    for r, reason in corrupt[:60]:
        print(f"      - {r['id']:<16} {r['name'][:28]:<28} num={r['number']:<9} {reason}")
    if len(corrupt) > 60:
        print(f"      ... and {len(corrupt) - 60} more")

    # Precise productId truth-map check: stored productId vs the unambiguous
    # (name, number) -> productId derived from TCGCSV. Catches the bundle
    # number-collision leak (e.g. a Mimikyu row pointing at the Lampent product).
    misaligned = find_productid_misalignments(rows, products)
    print(f"  MISALIGNED (productId truth-map): {len(misaligned)}")
    for m in misaligned[:60]:
        print(
            f"      - {m['id']:<16} {m['name'][:28]:<28} num={m['number']:<9} "
            f"pid {m['stored_pid']} -> {m['correct_pid']}"
        )
    if len(misaligned) > 60:
        print(f"      ... and {len(misaligned) - 60} more")


def main() -> None:
    set_ids = sys.argv[1:] or ["ble", "mcap"]
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        for sid in set_ids:
            audit_set(sid, conn)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
