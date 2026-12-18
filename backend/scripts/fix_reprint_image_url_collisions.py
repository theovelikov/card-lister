#!/usr/bin/env python3
"""Repair cross-assigned image/URL/price columns in TCGCSV reprint sets.

Reprint/promo sets (e.g. Trick or Trade BOOster Bundle) contain distinct cards
that share a card number (Mewtwo 056/172 vs Haunter 056/198, both normalize to
"56").  An older number-keyed enrichment pass cross-assigned the wrong
TCGPlayer product to such rows: the *local image, phash, name and number stay
correct* (so identification still works), but ``image_url_*``, ``tcgplayer_url``
and the price columns point at a different card.  The frontend renders the
``image_url_large`` CDN URL, so the match panel shows the wrong photo.

This script re-derives each row's correct TCGPlayer product from TCGCSV by
matching (cleaned name, normalized number) -> productId, and — only when the
row's *local image* already matches that product (phash guard) — corrects the
URL/image columns and rebuilds the price via the app's own enrichment.

It is idempotent and read-only for any row that is already correct.

Usage:
    python -m scripts.fix_reprint_image_url_collisions            # default: ttbb
    python -m scripts.fix_reprint_image_url_collisions ttbb ttbb23
    python -m scripts.fix_reprint_image_url_collisions --dry-run ttbb
"""

from __future__ import annotations

import argparse
import io
from collections import defaultdict

import imagehash
import requests
from PIL import Image

from app.db.database import DB_DIR, get_connection
from app.services.price_enrichment import refresh_card_price
from app.services.tcgcsv_api import fetch_group_products, find_group_id, product_id_from_url
from scripts.build_card_db import (
    TCGCSV_SUPPLEMENTAL_SETS,
    _clean_product_name,
    _normalize_card_number,
)
from scripts.cardbuild.image_hash import (
    compute_artwork_dhash,
    compute_artwork_hue_phash,
    compute_artwork_phash,
)

IMAGES_DIR = DB_DIR / "card_images"
PHASH_MATCH_THRESHOLD = 12  # local image must be this close to the correct product


def _group_id_for(set_id: str) -> int | None:
    for s in TCGCSV_SUPPLEMENTAL_SETS:
        if s["set_id"] == set_id:
            return s["group_id"]
    # Fall back to the app's own resolution (SET_ID_TO_GROUP_ID overrides,
    # ptcgoCode, name match, ...) so pokemontcg.io-sourced sets with the same
    # number-collision contamination (dpp/np/cel25c/...) can be repaired too.
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT set_name FROM cards WHERE set_id = ? AND language = 'en' LIMIT 1", (set_id,)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return find_group_id(set_id, row["set_name"])


def _phash(data: bytes) -> imagehash.ImageHash:
    return imagehash.phash(Image.open(io.BytesIO(data)))


def _base_name_key(name: str) -> str:
    """Reduce a card/product name to its bare identity ("Kirlia - 53/132
    (Prerelease)" -> "kirlia") for the fallback match."""
    return name.split(" - ")[0].strip().lower()


def _build_truth(products: list[dict]) -> tuple[dict, dict, dict]:
    """Return ((clean_name, norm_number) -> productId,
               (base_name, norm_number) -> productId,
               productId -> product).

    Keys that are ambiguous (same name+number, >1 productId, e.g. finish
    variants) are dropped so they are never auto-fixed.  The base-name map is
    a fallback for rows whose DB name lacks TCGCSV's " - NUM/TOT (Suffix)"
    decoration (pokemontcg.io-sourced promo sets); it is held to the same
    unambiguity rule and every fix is still phash-guarded.
    """
    key_to_pids: dict[tuple[str, str], set[int]] = defaultdict(set)
    base_to_pids: dict[tuple[str, str], set[int]] = defaultdict(set)
    by_pid: dict[int, dict] = {}
    for p in products:
        ext = {e["name"]: e.get("value", "") for e in p.get("extendedData", [])}
        raw = ext.get("Number")
        if not raw:
            continue
        norm = _normalize_card_number(raw)
        name = _clean_product_name(p.get("name", ""), norm)
        pid = p["productId"]
        key_to_pids[(name, norm)].add(pid)
        base_to_pids[(_base_name_key(name), norm)].add(pid)
        by_pid[pid] = p
    key_to_pid = {k: next(iter(v)) for k, v in key_to_pids.items() if len(v) == 1}
    base_to_pid = {k: next(iter(v)) for k, v in base_to_pids.items() if len(v) == 1}
    return key_to_pid, base_to_pid, by_pid


def _correct_pid_for(name: str, number: str, key_to_pid: dict, base_to_pid: dict) -> int | None:
    """Unambiguous truth productId for a row's (name, number), or None."""
    norm = _normalize_card_number(number)
    clean = _clean_product_name(name, norm)
    pid = key_to_pid.get((clean, norm))
    if pid is None:
        pid = base_to_pid.get((_base_name_key(clean), norm))
    return pid


def find_productid_misalignments(rows, products: list[dict]) -> list[dict]:
    """Rows whose stored tcgplayer_url productId disagrees with the unambiguous
    ``(name, number) -> productId`` truth derived from TCGCSV ``products``.

    Pure (no DB/network): ``rows`` is any iterable of mappings with ``id``,
    ``name``, ``number`` and ``tcgplayer_url`` keys. This is the guard that
    catches the bundle number-collision leak (e.g. a "Mimikyu 037/091" row whose
    URL points at the Lampent product).
    """
    key_to_pid, base_to_pid, _ = _build_truth(products)
    out: list[dict] = []
    for row in rows:
        correct = _correct_pid_for(row["name"], row["number"], key_to_pid, base_to_pid)
        if correct is None:
            continue  # ambiguous / unmatched — never auto-flag
        stored = product_id_from_url(row["tcgplayer_url"])
        if str(correct) != str(stored):
            out.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "number": row["number"],
                    "stored_pid": str(stored) if stored is not None else None,
                    "correct_pid": str(correct),
                }
            )
    return out


def validate_productid_alignment(set_id: str, products: list[dict] | None = None) -> list[dict]:
    """Misaligned rows for ``set_id`` (see :func:`find_productid_misalignments`).

    Fetches the set's DB rows and — unless ``products`` is injected (tests) — its
    authoritative TCGCSV products. Returns ``[]`` when the set has no TCGCSV group.
    """
    if products is None:
        group_id = _group_id_for(set_id)
        if group_id is None:
            return []
        products = fetch_group_products(group_id)
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT id, name, number, tcgplayer_url FROM cards WHERE set_id = ? AND language = 'en'",
            (set_id,),
        ).fetchall()
    finally:
        conn.close()
    return find_productid_misalignments(rows, products)


def _repair_wrong_image(conn, row, correct_pid: int, by_pid: dict, *, dry_run: bool) -> bool:
    """Re-image + rehash a row whose image/phash are themselves the wrong card.

    Used when the (name, number) -> productId truth is unambiguous but the row's
    local image does not match the correct product, so the conservative URL-only
    fix would skip it. Downloads the correct product image, recomputes the full
    hash family (so the identification index matches the right card), and updates
    the image/url columns. Returns True if a repair was applied (or simulated).
    """
    product = by_pid[correct_pid]
    img_url = product.get("imageUrl", "")
    if not img_url:
        print(f"[repair] {row['id']} {row['name']}: correct product {correct_pid} has no image — SKIP")
        return False
    url_400 = img_url.replace("_200w.jpg", "_400w.jpg")
    img = None
    for candidate in (url_400, img_url):
        try:
            img = Image.open(io.BytesIO(requests.get(candidate, timeout=30).content)).convert("RGB")
            break
        except Exception:
            continue
    if img is None:
        print(f"[repair] {row['id']} {row['name']}: failed to download correct image — SKIP")
        return False

    phash, phash_r, phash_g, phash_b = compute_artwork_phash(img)
    dhash, dhash_r, dhash_g, dhash_b = compute_artwork_dhash(img)
    hue = compute_artwork_hue_phash(img)
    new_small = f"https://tcgplayer-cdn.tcgplayer.com/product/{correct_pid}_200w.jpg"
    new_large = f"https://tcgplayer-cdn.tcgplayer.com/product/{correct_pid}_400w.jpg"
    new_url = product.get("url", "")
    print(
        f"[repair] {row['id']} {row['name']} {row['number']}: re-image + rehash -> pid {correct_pid}"
        + ("  [dry-run]" if dry_run else "")
    )
    if not dry_run:
        img.save(IMAGES_DIR / f"{row['id'].replace('/', '_')}.png")
        conn.execute(
            "UPDATE cards SET image_url_small=?, image_url_large=?, tcgplayer_url=?, "
            "phash=?, phash_r=?, phash_g=?, phash_b=?, "
            "dhash=?, dhash_r=?, dhash_g=?, dhash_b=?, hue_phash=? WHERE id=?",
            (
                new_small,
                new_large,
                new_url,
                phash,
                phash_r,
                phash_g,
                phash_b,
                dhash,
                dhash_r,
                dhash_g,
                dhash_b,
                hue,
                row["id"],
            ),
        )
    return True


def fix_set(set_id: str, *, dry_run: bool, repair_wrong_image: bool = False) -> None:
    group_id = _group_id_for(set_id)
    if group_id is None:
        print(f"[{set_id}] no TCGCSV group mapping; skipping")
        return

    products = fetch_group_products(group_id)
    key_to_pid, base_to_pid, by_pid = _build_truth(products)

    conn = get_connection()
    rows = conn.execute(
        "SELECT id, name, number, image_url_small, image_url_large, tcgplayer_url "
        "FROM cards WHERE set_id = ? AND language = 'en'",
        (set_id,),
    ).fetchall()

    to_refresh: list[str] = []
    fixed = skipped = 0
    for row in rows:
        stored_pid = product_id_from_url(row["tcgplayer_url"])
        norm = _normalize_card_number(row["number"])
        name = _clean_product_name(row["name"], norm)
        correct_pid = key_to_pid.get((name, norm))
        if correct_pid is None:
            correct_pid = base_to_pid.get((_base_name_key(name), norm))

        if correct_pid is None:
            continue  # ambiguous or unmatched — leave untouched
        if str(correct_pid) == str(stored_pid):
            continue  # already correct

        # Does the row's LOCAL image already match the correct product?
        local_path = IMAGES_DIR / f"{row['id'].replace('/', '_')}.png"
        local_matches = False
        dist: int | None = None
        if local_path.exists():
            try:
                local_hash = _phash(local_path.read_bytes())
                correct_url = by_pid[correct_pid].get("imageUrl", "").replace("_200w.jpg", "_400w.jpg")
                try:
                    correct_hash = _phash(requests.get(correct_url, timeout=20).content)
                except Exception:
                    # Some products lack the 400w rendition; retry the 200w original.
                    correct_url = by_pid[correct_pid].get("imageUrl", "")
                    correct_hash = _phash(requests.get(correct_url, timeout=20).content)
                dist = local_hash - correct_hash
                local_matches = dist <= PHASH_MATCH_THRESHOLD
            except Exception as e:
                print(f"[{set_id}] {row['id']} {row['name']}: phash check failed ({e})")

        if local_matches:
            # Image is already the correct card — repair only the URL/image columns.
            new_small = f"https://tcgplayer-cdn.tcgplayer.com/product/{correct_pid}_200w.jpg"
            new_large = f"https://tcgplayer-cdn.tcgplayer.com/product/{correct_pid}_400w.jpg"
            new_url = by_pid[correct_pid].get("url", "")
            print(
                f"[{set_id}] {row['id']} {row['name']} {row['number']}: "
                f"pid {stored_pid} -> {correct_pid} (local phash dist {dist})" + ("  [dry-run]" if dry_run else "")
            )
            if not dry_run:
                conn.execute(
                    "UPDATE cards SET image_url_small=?, image_url_large=?, tcgplayer_url=? WHERE id=?",
                    (new_small, new_large, new_url, row["id"]),
                )
                to_refresh.append(row["id"])
            fixed += 1
        elif repair_wrong_image:
            # Image/phash are themselves the wrong card, but the (name, number) ->
            # productId truth is unambiguous, so re-image + rehash from it.
            if _repair_wrong_image(conn, row, correct_pid, by_pid, dry_run=dry_run):
                if not dry_run:
                    to_refresh.append(row["id"])
                fixed += 1
            else:
                skipped += 1
        else:
            why = "no local image to verify" if dist is None else f"local image also wrong (phash dist {dist})"
            print(
                f"[{set_id}] {row['id']} {row['name']}: stored pid {stored_pid} != {correct_pid}, "
                f"{why} — SKIP (re-run with --repair-wrong-image)"
            )
            skipped += 1

    if not dry_run:
        conn.commit()
    conn.close()

    # Rebuild prices via the app's own collision-safe enrichment (keys off the
    # now-correct tcgplayer_url productId).
    for card_id in to_refresh:
        try:
            refresh_card_price(card_id)
            print(f"[{set_id}] {card_id}: price refreshed")
        except Exception as e:
            print(f"[{set_id}] {card_id}: price refresh failed: {e}")

    print(f"[{set_id}] done: {fixed} fixed, {skipped} skipped, {len(rows)} rows scanned")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("set_ids", nargs="*", default=["ttbb"], help="Set ids to repair (default: ttbb)")
    parser.add_argument("--dry-run", action="store_true", help="Report fixes without writing")
    parser.add_argument(
        "--repair-wrong-image",
        action="store_true",
        help="Also fix rows whose image/phash are themselves the wrong card "
        "(re-download the correct product image + recompute hashes). Only acts "
        "on rows whose (name, number) -> productId truth is unambiguous.",
    )
    args = parser.parse_args()
    for set_id in args.set_ids or ["ttbb"]:
        fix_set(set_id, dry_run=args.dry_run, repair_wrong_image=args.repair_wrong_image)


if __name__ == "__main__":
    main()
