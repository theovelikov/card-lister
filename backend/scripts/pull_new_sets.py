#!/usr/bin/env python3
"""Targeted card-DB updater: release calendar + new-set import + gap-fill.

A fast alternative to a full build_card_db.py run for keeping up with new
TCGplayer/TCGCSV releases:

  1. Prints a release calendar (TCGCSV groups −90d..+180d) with DB coverage,
     so upcoming sets stop being a surprise.
  2. Imports new sets: any pokemon-tcg-data GitHub set missing from the DB
     (full metadata), then any TCGCSV_SUPPLEMENTAL_SETS not yet in the DB.
  3. Gap-fills existing sets from TCGCSV (new promo numbers, stamped variants).
  4. Invalidates set_price_cache for touched sets.
  5. Downloads images + computes phash/dhash/hue hashes for new rows only.
  6. Asks a running backend to rebuild its in-memory hash index.
  7. Warns when the TCGplayer SKU catalog lacks the touched sets (refresh it
     with the Chrome extension's "Export & merge SKUs" button).

Usage:
    python scripts/pull_new_sets.py                  # everything, all mapped sets
    python scripts/pull_new_sets.py --sets mep me5   # limit gap-fill to these sets
    python scripts/pull_new_sets.py --calendar-only  # read-only: just the calendar
    python scripts/pull_new_sets.py --sets me55 --ja-sets M6a MF  # + Japanese sets TCGdex lacks
"""

import argparse
import csv
import html
import re
import shutil
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db.database import DB_PATH, get_connection, init_db
from app.services.tcgcsv_api import (
    POKEMON_JP_CATEGORY_ID,
    SET_ID_TO_GROUP_ID,
    fetch_all_groups,
    fetch_all_jp_groups,
    fetch_group_products,
    find_group_id,
    find_jp_group_id,
)
from scripts.build_card_db import (
    IMAGES_DIR,
    LIMITLESS_CDN,
    backfill_ja_metadata_tcgcsv,
    fetch_all_cards_from_github,
    fetch_limitless_set_detail,
    fetch_sets,
    fetch_tcgcsv_supplemental_cards,
    fetch_tcgcsv_universal_gap_fill,
    insert_cards,
    insert_cards_limitless,
)
from scripts.cardbuild.image_hash import (
    compute_artwork_dhash,
    compute_artwork_hue_phash,
    compute_artwork_phash,
    download_image,
)
from scripts.cardbuild.normalize import _normalize_card_number

BACKEND_BASE = "http://127.0.0.1:8000"
SKU_CSV_PATH = Path(__file__).resolve().parent.parent / "app" / "db" / "tcgplayer_skus.csv"

CALENDAR_PAST_DAYS = 90
CALENDAR_FUTURE_DAYS = 180


# ---------------------------------------------------------------------------
# Collision pinning for GitHub-imported sets
# ---------------------------------------------------------------------------


def _pin_name(name: str) -> str:
    """'Genesect EX (Team Plasma)' and 'Genesect-EX' both -> 'genesect ex'."""
    name = re.sub(r"\(.*?\)|\[.*?\]", "", name).replace("-", " ").replace("δ", "")
    return " ".join(name.lower().split())


def pin_collision_products(conn: sqlite3.Connection, set_ids: set[str]) -> None:
    """Store the TCGplayer url on GitHub rows whose card number is shared.

    GitHub rows of a brand-new set carry no tcgplayer url, and the price
    resolver can only tell same-numbered cards apart by the productId in that
    url (Classic Collection prints 106/106, 106/160 and 106/105). Without the
    pin every 106 got one sibling's price. Matches each row to its product by
    number + name; rows with a unique number are left to the number index.
    """
    for set_id in sorted(set_ids):
        rows = conn.execute(
            "SELECT id, name, number, set_name FROM cards WHERE set_id = ? AND language = 'en'", (set_id,)
        ).fetchall()
        if not rows:
            continue
        group_id = find_group_id(set_id, rows[0]["set_name"])
        if group_id is None:
            continue
        by_number: dict[str, list[dict]] = {}
        for product in fetch_group_products(group_id):
            ext = {e["name"]: e.get("value", "") for e in product.get("extendedData", [])}
            if ext.get("Number"):
                by_number.setdefault(_normalize_card_number(ext["Number"]), []).append(product)
        rows_per_number: dict[str, int] = {}
        for r in rows:
            num = _normalize_card_number(r["number"])
            rows_per_number[num] = rows_per_number.get(num, 0) + 1
        for r in rows:
            num = _normalize_card_number(r["number"])
            if rows_per_number[num] < 2:
                continue
            matches = [p for p in by_number.get(num, []) if _pin_name(p["name"]) == _pin_name(r["name"])]
            if len(matches) != 1:
                print(f"  ⚠ {r['id']} {r['name']}: {len(matches)} TCGCSV products match, not pinned")
                continue
            conn.execute("UPDATE cards SET tcgplayer_url = ? WHERE id = ?", (matches[0]["url"], r["id"]))
            print(f"  pinned {r['id']} {r['name']} -> product {matches[0]['productId']}")
    conn.commit()


# ---------------------------------------------------------------------------
# Japanese set import
# ---------------------------------------------------------------------------

# TCGCSV prints basic energies by 3-letter code; Limitless files them by letter.
_ENERGY_CODE_TO_LIMITLESS = {
    "GRA": "G",
    "FIR": "R",
    "WAT": "W",
    "LIG": "L",
    "PSY": "P",
    "FIG": "F",
    "DAR": "D",
    "MET": "M",
    "FAI": "Y",
}


def import_ja_sets(conn: sqlite3.Connection, set_ids: list[str]) -> set[str]:
    """Import Japanese sets that TCGdex hasn't published yet (--ja-sets M6a MF).

    TCGCSV's product list is the card roster: Limitless stops at the main set
    (M6a: 111 of 176, no secret rares). Each card uses the Limitless scan when
    Limitless has that number, else TCGplayer's 1000px image. Rows follow the
    Limitless stub shape (blank Japanese name, ja-{set}-{number} ids) and get
    English name/rarity/url from the scoped TCGCSV metadata backfill.
    """
    have = {r["set_id"] for r in conn.execute("SELECT DISTINCT set_id FROM cards WHERE language = 'ja'")}
    published = {g["groupId"]: (g.get("publishedOn") or "")[:10] for g in fetch_all_jp_groups()}
    imported: set[str] = set()
    for set_id in set_ids:
        if set_id in have:
            print(f"  {set_id}: already in DB, skipping")
            continue
        detail = fetch_limitless_set_detail(set_id)
        set_name = html.unescape(detail["set_name_en"]) or set_id
        group_id = find_jp_group_id(set_id, set_name)
        if group_id is None:
            print(f"  {set_id} ({set_name}): no TCGCSV group, skipping")
            continue
        limitless = set(detail["card_nums"])
        stubs = []
        for product in fetch_group_products(group_id, category_id=POKEMON_JP_CATEGORY_ID):
            ext = {e["name"]: e.get("value", "") for e in product.get("extendedData", [])}
            head = ext.get("Number", "").split("/")[0].strip()
            if not head:
                continue
            number = str(int(head)) if head.isdigit() else head
            letter = number if number.isdigit() else _ENERGY_CODE_TO_LIMITLESS.get(number)
            if letter in limitless:
                large = f"{LIMITLESS_CDN}/{set_id}/{set_id}_{letter}_R_JP_LG.png"
                small = large.replace("_LG.png", "_SM.png")
            else:
                large = product["imageUrl"].replace("_200w.jpg", "_in_1000x1000.jpg")
                small = product["imageUrl"]
            stubs.append(
                {
                    "id": f"ja-{set_id}-{number}",
                    "number": number,
                    "set_id": set_id,
                    "set_name": set_name,
                    "set_printed_total": detail["printed_total"],
                    "image_url_large": large,
                    "image_url_small": small,
                }
            )
        insert_cards_limitless(conn, stubs)
        release = published.get(group_id, "").replace("-", "/") or None
        conn.execute("UPDATE cards SET set_release_date = ? WHERE language = 'ja' AND set_id = ?", (release, set_id))
        conn.commit()
        print(f"  {set_id} ({set_name}): {len(stubs)} cards from TCGCSV group {group_id}")
        imported.add(set_id)
    if imported:
        backfill_ja_metadata_tcgcsv(conn, only_set_ids=imported)
    return imported


# ---------------------------------------------------------------------------
# Release calendar
# ---------------------------------------------------------------------------


def _parse_published(group: dict) -> datetime | None:
    raw = group.get("publishedOn") or ""
    try:
        return datetime.fromisoformat(raw.replace("Z", ""))
    except ValueError:
        return None


def print_release_calendar(conn: sqlite3.Connection) -> None:
    """Print recent + upcoming TCGCSV groups and whether each is in cards.db."""
    groups = fetch_all_groups()
    now = datetime.now()
    lo = now - timedelta(days=CALENDAR_PAST_DAYS)
    hi = now + timedelta(days=CALENDAR_FUTURE_DAYS)

    windowed = []
    for g in groups:
        published = _parse_published(g)
        if published and lo <= published <= hi:
            windowed.append((published, g))
    windowed.sort(key=lambda t: t[0])

    if not windowed:
        print("Release calendar: no TCGCSV groups in the window.")
        return

    # DB coverage: group_id -> card count, via the explicit override map plus
    # exact group-name-part matching against DB set names.
    db_sets = conn.execute(
        "SELECT set_id, set_name, COUNT(*) AS n FROM cards WHERE language='en' GROUP BY set_id"
    ).fetchall()
    counts_by_set_id = {r["set_id"]: r["n"] for r in db_sets}
    group_counts: dict[int, int] = {}
    for set_id, group_id in SET_ID_TO_GROUP_ID.items():
        if set_id in counts_by_set_id:
            group_counts[group_id] = group_counts.get(group_id, 0) + counts_by_set_id[set_id]
    names_to_count = {}
    for r in db_sets:
        names_to_count[r["set_name"].lower().strip()] = r["n"]

    print(f"\nRelease calendar (TCGCSV, {CALENDAR_PAST_DAYS}d back / {CALENDAR_FUTURE_DAYS}d ahead):")
    print(f"  {'date':<12} {'group':<52} {'abbr':<8} {'gid':<7} status")
    needs_pull = []
    for published, g in windowed:
        gid = g["groupId"]
        name = g.get("name", "")
        # "ME05: Pitch Black" -> name part "pitch black" matches DB set_name
        name_part = name.split(":", 1)[-1].strip().lower()
        count = group_counts.get(gid) or names_to_count.get(name_part) or names_to_count.get(name.lower().strip())
        future = published > now
        if count:
            status = f"IN DB ({count} cards)"
        elif future:
            status = "FUTURE (not in DB yet)"
        else:
            status = "MISSING — needs pull"
            needs_pull.append(name)
        print(
            f"  {published.date().isoformat():<12} {name[:50]:<52} {(g.get('abbreviation') or ''):<8} {gid:<7} {status}"
        )

    if needs_pull:
        print(f"\n  ⚠ {len(needs_pull)} released set(s) missing from the DB: {', '.join(needs_pull)}")
        print("    (add to TCGCSV_SUPPLEMENTAL_SETS / SET_ID_TO_GROUP_ID if they should be imported)")
    print()


# ---------------------------------------------------------------------------
# SKU catalog staleness check
# ---------------------------------------------------------------------------


def check_sku_catalog(conn: sqlite3.Connection, touched_set_ids: set[str]) -> None:
    """Warn when the TCGplayer SKU catalog CSV has no rows for touched sets."""
    if not touched_set_ids or not SKU_CSV_PATH.exists():
        return

    set_names = {
        r["set_name"].lower().strip(): r["set_id"]
        for r in conn.execute(
            f"SELECT DISTINCT set_id, set_name FROM cards WHERE set_id IN ({','.join('?' * len(touched_set_ids))})",
            tuple(touched_set_ids),
        ).fetchall()
    }

    present: set[str] = set()
    with open(SKU_CSV_PATH, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            catalog_set = (row.get("Set Name") or "").lower().strip()
            for name, set_id in set_names.items():
                # portal names carry prefixes ("ME05: Pitch Black") — substring match
                if set_id not in present and name and name in catalog_set:
                    present.add(set_id)
            if len(present) == len(set_names):
                break

    stale = set(set_names.values()) - present
    if stale:
        print(f"\n⚠ TCGplayer SKU catalog has NO rows for: {', '.join(sorted(stale))}")
        print("  New cards can't be exported to the Seller Portal until the catalog is refreshed:")
        print('  Seller Portal → Pricing → filter to the new set(s) → extension "Export & merge SKUs".')
    else:
        print("\nTCGplayer SKU catalog: touched sets present (per-card coverage not verified).")


# ---------------------------------------------------------------------------
# Set-scoped images + hashes
# ---------------------------------------------------------------------------
#
# Deliberately NOT build_card_db's download_all_images / compute_all_hashes:
# those sweep the whole table and re-attempt every historically-failed
# download (thousands of dead MTG/CDN URLs) — hours of work for a targeted
# pull. Here we only touch rows in the sets this run changed.


def download_set_images(conn: sqlite3.Connection, set_ids: set[str], workers: int = 8) -> None:
    from concurrent.futures import ThreadPoolExecutor

    rows = conn.execute(
        f"SELECT id, image_url_large FROM cards WHERE image_url_large IS NOT NULL "
        f"AND set_id IN ({','.join('?' * len(set_ids))})",
        tuple(set_ids),
    ).fetchall()
    todo = [
        r
        for r in rows
        if not (IMAGES_DIR / f"{r['id'].replace('/', '_')}.png").exists()
        or (IMAGES_DIR / f"{r['id'].replace('/', '_')}.png").stat().st_size == 0
    ]
    print(f"  Downloading {len(todo)} images ({len(rows) - len(todo)} cached)...")
    ok = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for _card_id, success in pool.map(lambda r: download_image(r["id"], r["image_url_large"], IMAGES_DIR), todo):
            ok += bool(success)
    print(f"  Downloaded {ok}/{len(todo)}.")


def compute_set_hashes(conn: sqlite3.Connection, set_ids: set[str]) -> None:
    from PIL import Image

    rows = conn.execute(
        f"SELECT id FROM cards WHERE (phash IS NULL OR dhash IS NULL OR hue_phash IS NULL) "
        f"AND image_url_large IS NOT NULL AND set_id IN ({','.join('?' * len(set_ids))})",
        tuple(set_ids),
    ).fetchall()
    print(f"  Computing hashes for {len(rows)} cards...")
    done = 0
    failed = 0
    for row in rows:
        card_id = row["id"]
        filepath = IMAGES_DIR / f"{card_id.replace('/', '_')}.png"
        if not filepath.exists() or filepath.stat().st_size == 0:
            failed += 1
            continue
        try:
            img = Image.open(filepath).convert("RGB")
            phash, pr, pg, pb = compute_artwork_phash(img)
            dhash, dr, dg, db = compute_artwork_dhash(img)
            hue = compute_artwork_hue_phash(img)
            conn.execute(
                "UPDATE cards SET phash=?, phash_r=?, phash_g=?, phash_b=?, "
                "dhash=?, dhash_r=?, dhash_g=?, dhash_b=?, hue_phash=? WHERE id=?",
                (phash, pr, pg, pb, dhash, dr, dg, db, hue, card_id),
            )
            done += 1
        except Exception as e:
            print(f"  Hash failed for {card_id}: {e}")
            failed += 1
    conn.commit()
    print(f"  Hashed {done}, failed {failed}.")


# ---------------------------------------------------------------------------
# Backend hash-index rebuild
# ---------------------------------------------------------------------------


def notify_backend_rebuild() -> None:
    try:
        resp = requests.post(f"{BACKEND_BASE}/api/cards/rebuild-index", timeout=300)
        resp.raise_for_status()
        print(f"Backend hash index rebuilt: {resp.json()}")
    except Exception as e:
        print(f"Backend not reachable for index rebuild ({e}).")
        print("Restart the backend (or POST /api/cards/rebuild-index) so scans see the new cards.")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description="Pull new sets / gap-fill card DB from TCGCSV")
    parser.add_argument("--sets", nargs="*", default=None, help="Limit gap-fill to these set_ids (default: all)")
    parser.add_argument("--ja-sets", nargs="*", default=[], help="Japanese set_ids to import (e.g. M6a MF)")
    parser.add_argument("--calendar-only", action="store_true", help="Only print the release calendar")
    parser.add_argument("--skip-images", action="store_true", help="Skip image download")
    parser.add_argument("--skip-hashes", action="store_true", help="Skip hash computation")
    parser.add_argument("--workers", type=int, default=8, help="Image download thread count")
    args = parser.parse_args()

    init_db()
    conn = get_connection()

    print_release_calendar(conn)
    if args.calendar_only:
        return

    backup = DB_PATH.with_name(f"{DB_PATH.name}.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(DB_PATH, backup)
    print(f"Backed up card DB to {backup.name}\n")

    touched: set[str] = set()

    print("Step 1: Import new sets from GitHub, then TCGCSV supplemental...")
    have = {r["set_id"] for r in conn.execute("SELECT DISTINCT set_id FROM cards WHERE language = 'en'")}
    new_sets = [s for s in fetch_sets() if s["id"] not in have]
    new_cards = fetch_all_cards_from_github(new_sets) if new_sets else []
    if new_cards:
        insert_cards(conn, new_cards)
        touched |= {c["set"]["id"] for c in new_cards}
        pin_collision_products(conn, {s["id"] for s in new_sets})
    supplemental_cards = fetch_tcgcsv_supplemental_cards(conn)
    if supplemental_cards:
        insert_cards(conn, supplemental_cards)
        touched |= {c["set"]["id"] for c in supplemental_cards}
    new_cards += supplemental_cards
    if not new_cards:
        print("  No new sets.")
    if args.ja_sets:
        print("\nStep 1b: Import Japanese sets...")
        touched |= import_ja_sets(conn, args.ja_sets)

    print("\nStep 2: Gap-fill existing sets from TCGCSV...")
    only = set(args.sets) if args.sets else None
    gap_cards = fetch_tcgcsv_universal_gap_fill(conn, only_set_ids=only)
    if gap_cards:
        insert_cards(conn, gap_cards)
        touched |= {c["set"]["id"] for c in gap_cards}
    else:
        print("  No gaps found.")

    if touched:
        print(f"\nStep 3: Invalidate price cache for: {', '.join(sorted(touched))}")
        for sid in touched:
            conn.execute("DELETE FROM set_price_cache WHERE set_id = ?", (sid,))
        conn.commit()
    else:
        print("\nNothing new — DB already up to date.")

    # Explicit --sets are always (re)processed for images/hashes so an
    # interrupted run can be resumed even when no new rows get inserted.
    work_sets = touched | (set(args.sets) if args.sets else set())

    if work_sets and not args.skip_images:
        print("\nStep 4: Download card images for touched sets...")
        download_set_images(conn, work_sets, workers=args.workers)

    if work_sets and not args.skip_hashes:
        print("\nStep 5: Compute perceptual hashes for touched sets...")
        compute_set_hashes(conn, work_sets)

    if work_sets:
        print("\nStep 6: Rebuild backend hash index...")
        notify_backend_rebuild()
        check_sku_catalog(conn, work_sets)

    total = conn.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
    print(f"\nDone. {len(gap_cards) + len(new_cards)} cards added; DB now has {total} cards.")


if __name__ == "__main__":
    main()
