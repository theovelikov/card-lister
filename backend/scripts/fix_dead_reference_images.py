#!/usr/bin/env python3
"""Repair catalogue rows whose reference image URL no longer resolves.

The card DB points most English rows at images.pokemontcg.io. Some of those
URLs have since gone away: the four McDonald's sets mcd14/15/17/18 return 404
for every card, and a handful of one-off rows (an Aquapolis Aipom, an HGSS
promo, an SV promo) lost either the small scan or both. A dead URL is worse
than an ugly one — the review panel and listings render a broken image, and a
row that was never hashed (no phash) cannot be identified from a scan at all.

Repair chain, first source that yields a verified card image wins:

  1. sibling   — one of image_url_small/image_url_large still resolves, so the
                 dead column is simply repointed at the live one. No download
                 and no re-hash: the artwork is unchanged.
  2. limitless — the clean English print at
                 <CDN>/tpci/<PTCGO_CODE>/<CODE>_<nnn>_R_EN_LG.png
  3. tcgcsv    — the TCGPlayer product scan for the set's group, matched on the
                 card number (this is what covers the McDonald's sets).

Downloads are verified to look like a card (portrait, card-shaped, not a
placeholder) before anything is written, saved under DATA_DIR/card_images/ and
served from /card-images/<file>, and the artwork hashes are recomputed from the
new scan — which is what makes a previously unhashed row scannable.

Usage:
    python scripts/fix_dead_reference_images.py --set-ids mcd14,mcd15   # scan only
    python scripts/fix_dead_reference_images.py --card-ids ecard2-67 --apply
    python scripts/fix_dead_reference_images.py --all --apply           # whole EN catalogue
"""

from __future__ import annotations

import argparse
import io
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

_BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BACKEND_DIR))

from app.db.database import get_connection
from app.services.tcgcsv_api import SET_ID_TO_GROUP_ID, fetch_group_products, find_group_id
from scripts.cardbuild.image_hash import (
    IMAGES_DIR,
    SESSION,
    compute_artwork_dhash,
    compute_artwork_hue_phash,
    compute_artwork_phash,
)

LIMITLESS_EN_CDN = "https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com/tpci"

# A real card scan is portrait and close to the 63x88mm ratio (0.716). The
# TCGPlayer "image coming soon" placeholder is square, so the aspect window
# rejects it without needing to fingerprint the placeholder itself.
MIN_WIDTH = 200
ASPECT_RANGE = (0.60, 0.85)


def url_alive(url: str | None) -> bool:
    """True when the URL serves something (any 2xx). Local paths count as alive."""
    if not url:
        return False
    if not url.startswith("http"):
        return True
    try:
        resp = SESSION.get(url, timeout=30, stream=True)
        alive = resp.status_code == 200
        resp.close()
        return alive
    except Exception:
        return False


def fetch_card_image(url: str) -> Image.Image | None:
    """Download a replacement and reject anything that isn't card-shaped."""
    try:
        resp = SESSION.get(url, timeout=30)
        if resp.status_code != 200:
            return None
        image = Image.open(io.BytesIO(resp.content)).convert("RGB")
    except Exception:
        return None
    if image.width < MIN_WIDTH:
        return None
    aspect = image.width / image.height
    if not ASPECT_RANGE[0] <= aspect <= ASPECT_RANGE[1]:
        return None
    return image


def limitless_url(ptcgo_code: str | None, number: str) -> str | None:
    if not ptcgo_code or not number or not number.isdigit():
        return None
    return f"{LIMITLESS_EN_CDN}/{ptcgo_code}/{ptcgo_code}_{int(number):03d}_R_EN_LG.png"


def _normalize_number(raw: str) -> str:
    """'003/012' and '3' both key as '3'; 'HGSS18' keys as itself, upper-cased."""
    head = (raw or "").split("/")[0].strip().upper()
    return head.lstrip("0") or head


_PRODUCT_CACHE: dict[str, dict[str, str]] = {}


def tcgcsv_images(set_id: str, set_name: str) -> dict[str, str]:
    """number -> product image URL for a set, fetched once per run."""
    if set_id in _PRODUCT_CACHE:
        return _PRODUCT_CACHE[set_id]

    group_id = SET_ID_TO_GROUP_ID.get(set_id) or find_group_id(set_id, set_name)
    images: dict[str, str] = {}
    if group_id:
        try:
            for product in fetch_group_products(group_id):
                number = next(
                    (e["value"] for e in product.get("extendedData", []) if e["name"] == "Number"),
                    None,
                )
                image_url = product.get("imageUrl")
                if not number or not image_url:
                    continue
                # The listed URL is a 200px thumbnail; the same product serves a
                # full-size scan, which is what the hashes should be built from.
                images.setdefault(_normalize_number(number), image_url.replace("_200w.jpg", "_in_1000x1000.jpg"))
        except Exception as exc:  # network or schema drift — treated as "no source"
            print(f"  ! TCGCSV lookup failed for {set_id}: {exc}")

    _PRODUCT_CACHE[set_id] = images
    return images


def find_replacement(row: dict) -> tuple[str, Image.Image | None, str] | None:
    """Return (strategy, image, url) for the first source that resolves."""
    small_alive = url_alive(row["image_url_small"])
    large_alive = url_alive(row["image_url_large"])
    if small_alive and large_alive:
        return None
    if small_alive or large_alive:
        return ("sibling", None, row["image_url_small"] if small_alive else row["image_url_large"])

    url = limitless_url(row["set_ptcgo_code"], row["number"])
    if url:
        image = fetch_card_image(url)
        if image is not None:
            return ("limitless", image, url)

    url = tcgcsv_images(row["set_id"], row["set_name"]).get(_normalize_number(row["number"]))
    if url:
        image = fetch_card_image(url)
        if image is not None:
            return ("tcgcsv", image, url)

    return None


def repair(row: dict, found: tuple[str, Image.Image | None, str], apply: bool) -> None:
    strategy, image, url = found
    conn = get_connection()
    try:
        if strategy == "sibling":
            dead = "image_url_small" if row["image_url_small"] != url else "image_url_large"
            print(f"  {row['id']}: {dead} dead -> repointed at the surviving scan")
            if apply:
                conn.execute(f"UPDATE cards SET {dead}=? WHERE id=?", (url, row["id"]))
                conn.commit()
            return

        local_name = f"{row['id'].replace('/', '_')}.png"
        served_url = f"/card-images/{local_name}"
        hashed = "re-hashed" if row["has_hash"] else "NEWLY HASHED (was unscannable)"
        print(f"  {row['id']}: dead -> {strategy} {url} [{hashed}]")
        if not apply:
            return

        IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        image.save(IMAGES_DIR / local_name)
        phash, pr, pg, pb = compute_artwork_phash(image)
        dhash, dr, dg, db = compute_artwork_dhash(image)
        hue = compute_artwork_hue_phash(image)
        conn.execute(
            "UPDATE cards SET image_url_small=?, image_url_large=?, "
            "phash=?, phash_r=?, phash_g=?, phash_b=?, "
            "dhash=?, dhash_r=?, dhash_g=?, dhash_b=?, hue_phash=? WHERE id=?",
            (served_url, served_url, phash, pr, pg, pb, dhash, dr, dg, db, hue, row["id"]),
        )
        conn.commit()
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--card-ids", help="Comma-separated card ids to check")
    parser.add_argument("--set-ids", help="Comma-separated set ids to check")
    parser.add_argument("--all", action="store_true", help="Check the whole English catalogue")
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--apply", action="store_true", help="Write changes (default: report only)")
    args = parser.parse_args()

    if not (args.card_ids or args.set_ids or args.all):
        parser.error("pass --card-ids, --set-ids or --all")

    where = ["language = 'en'", "game = 'pokemon'", "image_url_large LIKE 'http%'"]
    params: list[str] = []
    if args.card_ids:
        ids = [c.strip() for c in args.card_ids.split(",") if c.strip()]
        where.append(f"id IN ({','.join('?' for _ in ids)})")
        params.extend(ids)
    if args.set_ids:
        sets = [s.strip() for s in args.set_ids.split(",") if s.strip()]
        where.append(f"set_id IN ({','.join('?' for _ in sets)})")
        params.extend(sets)

    conn = get_connection()
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, number, set_id, set_name, set_ptcgo_code, "
                "image_url_small, image_url_large, phash IS NOT NULL AS has_hash "
                f"FROM cards WHERE {' AND '.join(where)}",
                params,
            )
        ]
    finally:
        conn.close()

    print(f"Checking {len(rows)} reference images...")
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        found = list(pool.map(lambda r: (r, find_replacement(r)), rows))

    broken = [(row, result) for row, result in found if result is not None]
    unfixable = [row for row, result in found if result is None and not url_alive(row["image_url_large"])]

    if not broken and not unfixable:
        print("No dead reference images found.")
        return 0

    print(f"\n{len(broken)} repairable:")
    for row, result in sorted(broken, key=lambda t: t[0]["id"]):
        repair(row, result, args.apply)

    if unfixable:
        print(f"\n{len(unfixable)} dead with no replacement source:")
        for row in sorted(unfixable, key=lambda r: r["id"]):
            print(f"  {row['id']} ({row['set_id']} #{row['number']}) — {row['image_url_large']}")

    if not args.apply:
        print("\n(dry run — pass --apply to write)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
