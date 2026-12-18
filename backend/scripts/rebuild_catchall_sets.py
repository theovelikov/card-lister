#!/usr/bin/env python3
"""Rebuild catch-all TCGCSV sets (ble, mcap) keyed by TCGPlayer productId.

These sets are catalogues of same-number reprints (cosmos-holo / cracked-ice
blister exclusives, misc promos) where many genuinely different cards share a
normalized card number.  The old number-based identity (a) collapsed distinct
finish-variant products into one row and (b) let number-keyed price enrichment
cross-assign URLs/prices between unrelated cards.

This rebuild gives every numbered TCGPlayer product its own row (id
"{set_id}-p{productId}"), so identity is collision-proof.  It then redownloads
each card's own image and recomputes perceptual hashes, and writes correct
per-product prices.

Inventory stores cards denormalized (name/set/number/finish), never the cards.db
id, so re-keying has no downstream references to update.

Usage: cd backend && .venv/bin/python scripts/rebuild_catchall_sets.py [ble mcap]
"""

import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db.database import DB_PATH, get_connection, init_db
from app.services.tcgcsv_api import SET_ID_TO_GROUP_ID, fetch_group_products, fetch_set_price_index
from scripts.build_card_db import (
    IMAGES_DIR,
    _clean_product_name,
    _normalize_card_number,
    _tcgcsv_card_type_to_supertype,
    compute_artwork_dhash,
    compute_artwork_hue_phash,
    compute_artwork_phash,
    download_image,
)

# set_id -> display metadata (mirrors TCGCSV_SUPPLEMENTAL_SETS in build_card_db).
# These are productId-keyed sets where many distinct cards share a normalized
# number, so they must be keyed by productId rather than number.
#   ble/dke/mcap/ppsc are index-EXCLUDED reprint catalogues (every card is a
#     same-artwork reprint, surfaced only as a phash twin of its base card).
#     dke ("Deck Exclusives") is mostly the non-holo theme-deck printing of a
#     base set's holo rare, so its rows are named "<card> - <num> (<origin set>)".
#   tcgc is index-EXCLUDED too: the 3 decks reuse identical printed numbers
#     (021/034 -> Poke Ball CLV / Poke Ball CLC / Drops in the Ocean CLB) so it
#     needs productId keying, and 93 of its 102 rows are same-artwork reprints
#     that outrank the printing they reprint. Its brand-new cards (Sun Seed,
#     Drops in the Ocean, ...) stay scannable via UNIQUE_ART_CARD_IDS.
CATCHALL_SETS: dict[str, dict] = {
    "ble": {"set_name": "Blister Exclusives", "abbreviation": "BLE", "series": "Other"},
    "dke": {"set_name": "Deck Exclusives", "abbreviation": "DKE", "series": "Other"},
    "mcap": {"set_name": "Miscellaneous Cards & Products", "abbreviation": "MCAP", "series": "Other"},
    "ppsc": {"set_name": "Prize Pack Series Cards", "abbreviation": "PPSC", "series": "Other"},
    "tcgc": {"set_name": "Trading Card Game Classic", "abbreviation": "CL", "series": "Other"},
}

# Keep in lockstep with the build script's re-seed guard: a set listed here but
# not there can be silently re-seeded with number-keyed shadow duplicates.
from scripts.cardbuild.set_metadata import PRODUCTID_KEYED_SET_IDS

assert set(CATCHALL_SETS) == set(PRODUCTID_KEYED_SET_IDS), (
    f"CATCHALL_SETS {sorted(CATCHALL_SETS)} out of sync with "
    f"PRODUCTID_KEYED_SET_IDS {sorted(PRODUCTID_KEYED_SET_IDS)} (set_metadata.py)"
)

# Parenthetical finish/variant tags worth preserving for display (e.g. so the
# match UI can show "Cosmos Holo").  Other parentheticals (set names, promo
# origins) are dropped from the variant field.
_FINISH_RE = re.compile(r"\(([^)]*(?:Cosmos|Cracked Ice|Holo|Reverse Holo)[^)]*)\)", re.IGNORECASE)


def _extract_finish(product_name: str) -> str | None:
    m = _FINISH_RE.search(product_name)
    return m.group(1).strip() if m else None


def _ext(product: dict) -> dict:
    return {e["name"]: e.get("value", "") for e in product.get("extendedData", [])}


def _build_rows(products: list[dict], set_id: str, by_product: dict[str, dict]) -> list[dict]:
    meta = CATCHALL_SETS[set_id]
    now = datetime.now(UTC).isoformat()
    rows: list[dict] = []
    for product in products:
        ed = _ext(product)
        raw_number = ed.get("Number")
        if not raw_number:
            continue  # sealed products / code cards
        pid = product.get("productId")
        if pid is None:
            continue
        raw_number = raw_number.strip()
        norm = _normalize_card_number(raw_number)
        name = _clean_product_name(product.get("name", ""), norm)
        image_small = product.get("imageUrl", "") or ""
        image_large = image_small.replace("_200w.jpg", "_400w.jpg") if image_small else ""
        price = by_product.get(str(pid), {})
        subtypes = price.get("subtypes") or {}
        rows.append(
            {
                "id": f"{set_id}-p{pid}",
                "name": name,
                "number": raw_number,
                "set_id": set_id,
                "set_name": meta["set_name"],
                "set_series": meta["series"],
                "set_ptcgo_code": meta["abbreviation"],
                "rarity": ed.get("Rarity"),
                "supertype": _tcgcsv_card_type_to_supertype(ed.get("Card Type", "")),
                "variant": _extract_finish(product.get("name", "")),
                "image_url_small": image_small or None,
                "image_url_large": image_large or None,
                "tcgplayer_url": product.get("url") or None,
                "market": price.get("market"),
                "low": price.get("low"),
                "mid": price.get("mid"),
                "high": price.get("high"),
                "prices_json": json.dumps(subtypes) if subtypes else None,
                "updated_at": now,
            }
        )
    return rows


def _replace_set(conn, set_id: str, rows: list[dict]) -> None:
    conn.execute("DELETE FROM cards WHERE set_id = ? AND language = 'en'", (set_id,))
    conn.executemany(
        """INSERT INTO cards (
            id, name, number, set_id, set_name, set_series, set_ptcgo_code,
            rarity, supertype, variant, language,
            image_url_small, image_url_large, tcgplayer_url,
            tcgplayer_price_market, tcgplayer_price_low, tcgplayer_price_mid,
            tcgplayer_price_high, tcgplayer_prices_json, tcgplayer_updated_at
        ) VALUES (
            :id, :name, :number, :set_id, :set_name, :set_series, :set_ptcgo_code,
            :rarity, :supertype, :variant, 'en',
            :image_url_small, :image_url_large, :tcgplayer_url,
            :market, :low, :mid, :high, :prices_json, :updated_at
        )""",
        rows,
    )
    conn.commit()


def _hash_rows(conn, rows: list[dict], images_dir: Path, workers: int = 8) -> tuple[int, int]:
    # Download images in parallel (network-bound); hash sequentially (CPU-bound).
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(lambda r: download_image(r["id"], r["image_url_large"] or "", images_dir), rows))

    hashed = 0
    failed = 0
    for row in rows:
        card_id = row["id"]
        filepath = images_dir / f"{card_id.replace('/', '_')}.png"
        if not (filepath.exists() and filepath.stat().st_size > 0):
            failed += 1
            continue
        try:
            img = Image.open(filepath).convert("RGB")
            phash, pr, pg, pb = compute_artwork_phash(img)
            dhash, dr, dg, db = compute_artwork_dhash(img)
            hue = compute_artwork_hue_phash(img)
            conn.execute(
                """UPDATE cards SET phash=?, phash_r=?, phash_g=?, phash_b=?,
                       dhash=?, dhash_r=?, dhash_g=?, dhash_b=?, hue_phash=?
                   WHERE id=?""",
                (phash, pr, pg, pb, dhash, dr, dg, db, hue, card_id),
            )
            hashed += 1
        except Exception as e:
            print(f"    hash failed for {card_id}: {e}")
            failed += 1
        if hashed % 100 == 0 and hashed:
            conn.commit()
    conn.commit()
    return hashed, failed


def _num_and_total(number: str) -> tuple[str, str | None]:
    """Split a printed number into (normalized_number, total). '085/197' -> ('85','197')."""
    parts = number.split("/")
    norm = _norm_one(parts[0])
    total = None
    if len(parts) > 1 and parts[1].strip():
        t = parts[1].strip()
        total = str(int(t)) if t.isdigit() else t
    return norm, total


def _norm_one(num: str) -> str:
    n = num.strip()
    return str(int(n)) if n.isdigit() else n.lower()


def _base_name(name: str) -> str:
    """Strip reprint/finish suffixes to recover the base card name.

    "Archaludon ex (Surging Sparks Stamped)" -> "Archaludon ex"
    "Duraludon - SWSH028" -> "Duraludon"
    "Slowpoke - 32/83 (Toys R Us)" -> "Slowpoke"
    """
    cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", name)
    cleaned = re.sub(r"\s*-\s*[A-Za-z]*\d+(?:/\d+)?\s*$", "", cleaned)
    return cleaned.strip()


def backfill_reprint_images(conn) -> None:
    """Give imageless ble/mcap rows a photo + hashes from their base-set twin.

    Some TCGPlayer products have no CDN image (HTTP 403).  Because these are
    same-artwork reprints, we donate the matching base card's image URL and its
    already-computed perceptual hashes, identified by name + printed number
    (+ set total when present) so the artwork is an exact match.
    """
    ph = ",".join("?" for _ in CATCHALL_SETS)
    catchall = list(CATCHALL_SETS)
    rows = conn.execute(
        f"SELECT id, name, number, set_id FROM cards WHERE set_id IN ({ph}) AND language='en' AND phash IS NULL",
        catchall,
    ).fetchall()
    if not rows:
        print("\nNo imageless reprint rows to backfill.")
        return
    print(f"\nBackfilling {len(rows)} imageless reprint rows from base-set twins...")
    donated = 0
    for row in rows:
        norm, total = _num_and_total(row["number"])
        base = _base_name(row["name"])
        # Fetch same-name base-set candidates, then match number/total in Python
        # (handles case-insensitive alphanumeric numbers like "SWSH028").
        candidates = conn.execute(
            f"SELECT number, set_printed_total, image_url_small, image_url_large, "
            f"phash, phash_r, phash_g, phash_b, dhash, dhash_r, dhash_g, dhash_b, hue_phash "
            f"FROM cards WHERE strip_accents(lower(name)) = strip_accents(lower(?)) "
            f"AND set_id NOT IN ({ph}) AND language='en' AND phash IS NOT NULL",
            (base, *catchall),
        ).fetchall()
        donor = None
        fallback = None
        for cand in candidates:
            if _norm_one(cand["number"].split("/")[0]) != norm:
                continue
            fallback = fallback or cand
            cand_total = cand["number"].split("/")[1].strip() if "/" in cand["number"] else None
            cand_total = cand_total or (str(cand["set_printed_total"]) if cand["set_printed_total"] else None)
            if not total or (cand_total and _norm_one(cand_total) == _norm_one(total)):
                donor = cand
                break
        donor = donor or fallback
        if not donor:
            continue
        conn.execute(
            """UPDATE cards SET image_url_small=?, image_url_large=?,
                   phash=?, phash_r=?, phash_g=?, phash_b=?,
                   dhash=?, dhash_r=?, dhash_g=?, dhash_b=?, hue_phash=?
               WHERE id=?""",
            (
                donor["image_url_small"],
                donor["image_url_large"],
                donor["phash"],
                donor["phash_r"],
                donor["phash_g"],
                donor["phash_b"],
                donor["dhash"],
                donor["dhash_r"],
                donor["dhash_g"],
                donor["dhash_b"],
                donor["hue_phash"],
                row["id"],
            ),
        )
        donated += 1
    conn.commit()
    print(f"  Donated images + hashes to {donated}/{len(rows)} rows.")


def rebuild_set(conn, set_id: str, images_dir: Path) -> None:
    group_id = SET_ID_TO_GROUP_ID[set_id]
    print(f"\n=== Rebuilding {set_id} (group {group_id}) ===")
    products = fetch_group_products(group_id)
    index = fetch_set_price_index(group_id)
    rows = _build_rows(products, set_id, index.by_product)
    print(f"  {len(products)} products -> {len(rows)} numbered cards")
    _replace_set(conn, set_id, rows)
    print(f"  Inserted {len(rows)} rows; downloading images + hashing...")
    hashed, failed = _hash_rows(conn, rows, images_dir)
    priced = sum(1 for r in rows if r["market"] is not None)
    print(f"  Done: hashed={hashed}, failed={failed}, priced={priced}")


def main() -> None:
    args = [a for a in sys.argv[1:] if a != "--backfill"]
    backfill_only = "--backfill" in sys.argv
    set_ids = args or ["ble", "mcap"]
    init_db()
    images_dir = IMAGES_DIR
    images_dir.mkdir(parents=True, exist_ok=True)
    conn = get_connection()
    try:
        if not backfill_only:
            for sid in set_ids:
                if sid not in CATCHALL_SETS:
                    print(f"Skipping unknown catch-all set: {sid}")
                    continue
                rebuild_set(conn, sid, images_dir)
            # Force these sets to re-price on next enrichment with the fixed logic.
            ph = ",".join("?" for _ in CATCHALL_SETS)
            conn.execute(f"DELETE FROM set_price_cache WHERE set_id IN ({ph})", list(CATCHALL_SETS))
            conn.commit()
        backfill_reprint_images(conn)
    finally:
        conn.close()
    print(f"\nDB: {DB_PATH}")


if __name__ == "__main__":
    main()
