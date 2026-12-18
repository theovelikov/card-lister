#!/usr/bin/env python3
"""Seed the stamped print of a promo as its own catalogue row.

TCGPlayer sells a commemorative reprint as a product of its own — "Professor
Burnet - SWSH167 (25th Anniversary Stamp)" (247300) next to the plain "Professor
Burnet - SWSH167" (247299) — at its own price. When the catalogue carries only
the plain row, every scan of the stamped card lands on it: the stamp is ~1.5% of
the face, so the artwork phash cannot separate the two, and the card is listed
and priced as the wrong product.

build_card_db already knows how to model these (``variant='stamped'``, card id
``<set>-<number>-stamped``, see ``_is_stamped_product``), but only for the sets
it gap-fills. This script applies the same shape to any set, on its own:

  * every stamped TCGPlayer product in the set's group whose plain sibling is
    already a row is added as ``<base_id>-stamped``;
  * the row is cloned from that sibling, so it inherits the set metadata, the
    attacks, the rarity — everything the price feed does not carry — and differs
    only in id, name, variant, image and TCGPlayer product;
  * the image is mirrored under DATA_DIR/card_images and the artwork phash,
    dhash and hue hashes are computed from it exactly as build_card_db does, so
    the new row is searchable the moment the index rebuilds.

Existing rows are never rewritten: re-running is a no-op. Sets that were re-keyed
by productId (ble/dke/mcap/ppsc/tcgc) are refused outright — a number-keyed row
there is the shadow-duplicate bug, not a variant.

Usage:
    python scripts/add_stamped_variants.py --set-ids swshp                     # report only
    python scripts/add_stamped_variants.py --set-ids swshp --numbers SWSH167 --apply
"""

from __future__ import annotations

import argparse
import re
import sys
from io import BytesIO
from pathlib import Path

from PIL import Image

_BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BACKEND_DIR))

from app.db.database import get_connection
from app.services.tcgcsv_api import SET_ID_TO_GROUP_ID, fetch_group_products, find_group_id
from scripts.build_card_db import _is_stamped_product
from scripts.cardbuild.image_hash import (
    IMAGES_DIR,
    SESSION,
    compute_artwork_dhash,
    compute_artwork_hue_phash,
    compute_artwork_phash,
)
from scripts.cardbuild.normalize import _normalize_card_number
from scripts.cardbuild.set_metadata import PRODUCTID_KEYED_SET_IDS

# Columns copied verbatim from the plain print. Everything not listed here is
# either the row's identity or something the stamped product overrides below.
_CLONED_COLUMNS = (
    "number",
    "set_id",
    "set_name",
    "set_series",
    "set_printed_total",
    "set_total",
    "set_release_date",
    "set_ptcgo_code",
    "set_symbol_url",
    "rarity",
    "supertype",
    "subtypes",
    "hp",
    "types",
    "artist",
    "flavor_text",
    "evolves_from",
    "national_pokedex_numbers",
    "legalities",
    "rules",
    "attacks_json",
    "weaknesses_json",
    "resistances_json",
    "retreat_cost",
    "language",
    "game",
)


_STAMP_PARENTHETICAL_RE = re.compile(r"\(([^)]*\bStamp(?:ed)?\b[^)]*)\)", re.IGNORECASE)


def _stamp_label(product_name: str) -> str:
    """What the stamp is called, e.g. "25th Anniversary Stamp" or "Staff".

    TCGPlayer marks it either as a parenthetical ("(Pitch Black Stamped)") or as
    a trailing "[Staff]" tag that sits outside the parentheses, next to an
    unrelated one like "(Prerelease)" — so the parenthetical is only trusted
    when it is the one that actually says "stamp".
    """
    match = _STAMP_PARENTHETICAL_RE.search(product_name)
    if match:
        return match.group(1).strip()
    return "Staff" if "[staff]" in product_name.lower() else "Stamped"


def _stamped_name(base_name: str, product_name: str) -> str:
    """The catalogue name for the stamped row.

    Keeps the stamp visible wherever the card is shown or titled — two rows both
    reading "Professor Burnet" is how a stamped card gets listed as a plain one
    by hand, after the matcher got it right.
    """
    return f"{base_name} ({_stamp_label(product_name)})"


def _fetch(url: str) -> Image.Image | None:
    try:
        resp = SESSION.get(url, timeout=30)
        resp.raise_for_status()
        return Image.open(BytesIO(resp.content)).convert("RGB")
    except Exception as e:  # network, 403, or a body that is not an image
        print(f"    ! image fetch failed ({url}): {e}")
        return None


def _stamped_products(set_id: str, set_name: str) -> list[dict]:
    group_id = SET_ID_TO_GROUP_ID.get(set_id) or find_group_id(set_id, set_name)
    if group_id is None:
        print(f"  {set_id}: no TCGCSV group — skipped")
        return []
    return [p for p in fetch_group_products(group_id) if _is_stamped_product(p.get("name", ""))]


def _base_rows(conn, set_id: str) -> dict[str, dict]:
    """Plain (non-stamped) rows of a set, keyed by normalized card number."""
    rows = conn.execute(
        "SELECT * FROM cards WHERE set_id = ? AND language = 'en' AND (variant IS NULL OR variant != 'stamped')",
        (set_id,),
    ).fetchall()
    return {_normalize_card_number(r["number"]): dict(r) for r in rows}


def seed_set(conn, set_id: str, numbers: set[str] | None, apply: bool) -> int:
    row = conn.execute("SELECT set_name FROM cards WHERE set_id = ? LIMIT 1", (set_id,)).fetchone()
    if row is None:
        print(f"  {set_id}: not in the catalogue — skipped")
        return 0
    if set_id in PRODUCTID_KEYED_SET_IDS:
        print(f"  {set_id}: productId-keyed catch-all set — use rebuild_catchall_sets.py instead")
        return 0

    products = _stamped_products(set_id, row["set_name"])
    if not products:
        print(f"  {set_id}: no stamped products on TCGCSV")
        return 0
    bases = _base_rows(conn, set_id)

    added = 0
    for product in products:
        raw_number = next(
            (e.get("value", "") for e in product.get("extendedData", []) if e["name"] == "Number"),
            "",
        )
        number = _normalize_card_number(raw_number)
        if numbers is not None and number not in numbers:
            continue
        base = bases.get(number)
        product_name = product.get("name", "")
        if base is None:
            print(f"  {product_name}: no plain row for #{number or '?'} — skipped")
            continue

        card_id = f"{base['id']}-stamped"
        if conn.execute("SELECT 1 FROM cards WHERE id = ?", (card_id,)).fetchone():
            print(f"  {card_id}: already present")
            continue

        image_small = product.get("imageUrl") or ""
        image_large = image_small.replace("_200w.jpg", "_400w.jpg")
        name = _stamped_name(base["name"], product_name)
        print(f"  + {card_id}: {name}  <- {product.get('url')}")
        if not apply:
            added += 1
            continue

        image = _fetch(image_large) if image_large else None
        if image is None:
            print(f"    ! {card_id} not added: the stamped print has no usable image")
            continue

        IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        image.save(IMAGES_DIR / f"{card_id.replace('/', '_')}.png")
        phash, pr, pg, pb = compute_artwork_phash(image)
        dhash, dr, dg, db = compute_artwork_dhash(image)
        hue = compute_artwork_hue_phash(image)

        columns = [
            "id",
            "name",
            "variant",
            "image_url_small",
            "image_url_large",
            "tcgplayer_url",
            "phash",
            "phash_r",
            "phash_g",
            "phash_b",
            "dhash",
            "dhash_r",
            "dhash_g",
            "dhash_b",
            "hue_phash",
            *_CLONED_COLUMNS,
        ]
        values = [
            card_id,
            name,
            "stamped",
            image_small,
            image_large,
            product.get("url"),
            phash,
            pr,
            pg,
            pb,
            dhash,
            dr,
            dg,
            db,
            hue,
            *(base[c] for c in _CLONED_COLUMNS),
        ]
        conn.execute(
            f"INSERT INTO cards ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
            values,
        )
        conn.commit()
        added += 1

    return added


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--set-ids", required=True, help="Comma-separated set ids (e.g. swshp)")
    parser.add_argument("--numbers", help="Comma-separated card numbers to limit the run to (e.g. SWSH167)")
    parser.add_argument("--apply", action="store_true", help="Write changes (default: report only)")
    args = parser.parse_args()

    numbers = (
        {_normalize_card_number(n.strip()) for n in args.numbers.split(",") if n.strip()} if args.numbers else None
    )
    conn = get_connection()
    try:
        total = sum(seed_set(conn, s.strip(), numbers, args.apply) for s in args.set_ids.split(",") if s.strip())
    finally:
        conn.close()

    print(f"\n{'Added' if args.apply else 'Would add'} {total} stamped row(s).")
    if not args.apply and total:
        print("Re-run with --apply to write them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
