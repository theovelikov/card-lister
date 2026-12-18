#!/usr/bin/env python3
"""
Backfill ALL non-numeric Japanese cards missed by the original Limitless scraper.

Handles:
  - NAN-prefixed cards (unnumbered promos, tournament prizes, energies)
  - Number+suffix variants (100r reverse holos, 33a/33b sub-deck variants)
  - Single-letter energy codes (already handled by backfill_ja_energies.py, skipped here)

Scrapes each Japanese set page on Limitless for non-numeric card identifiers
and inserts them into the database with Limitless CDN image URLs.
"""

import re
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.db.database import DB_PATH
from scripts.cardbuild.limitless import LIMITLESS_BASE, LIMITLESS_CDN, limitless_get

# Energy single-letter and three-letter codes (already handled, skip these)
ENERGY_CODES = {
    "G",
    "R",
    "W",
    "L",
    "P",
    "F",
    "D",
    "M",
    "Y",
    "g",
    "r",
    "w",
    "l",
    "p",
    "f",
    "d",
    "m",
    "y",
    "GRA",
    "FIR",
    "WAT",
    "LIG",
    "PSY",
    "FIG",
    "DAR",
    "MET",
    "FAI",
}


def fetch_ja_sets() -> list[str]:
    """Get all Japanese set IDs from Limitless."""
    print("Fetching Japanese set list from Limitless...")
    resp = limitless_get(f"{LIMITLESS_BASE}/cards/jp")
    set_ids = sorted(set(re.findall(r'/cards/jp/([A-Za-z0-9]+)(?:/|"|\')', resp.text)))
    print(f"  Found {len(set_ids)} sets.")
    return set_ids


def fetch_non_numeric_ids(set_id: str) -> tuple[list[str], str]:
    """Scrape a set page for non-numeric card IDs. Returns (ids, set_name_en)."""
    resp = limitless_get(f"{LIMITLESS_BASE}/cards/jp/{set_id}")

    title_match = re.search(r"<title>(.*?)\s*–\s*Limitless", resp.text)
    set_name_en = ""
    if title_match:
        raw = title_match.group(1).strip()
        set_name_en = re.sub(r"\s*\([A-Za-z0-9]+\)\s*$", "", raw).strip()

    all_ids = set(re.findall(rf"/cards/jp/{re.escape(set_id)}/([A-Za-z0-9]+)", resp.text))
    non_numeric = sorted(x for x in all_ids if not x.isdigit())

    # Exclude energy codes (handled separately)
    non_energy = [x for x in non_numeric if x not in ENERGY_CODES]

    return non_energy, set_name_en


def classify_card_id(card_num: str) -> str:
    """Classify a non-numeric card ID into a category."""
    if card_num.upper().startswith("NAN"):
        return "nan"
    if re.match(r"^\d+r$", card_num):
        return "reverse_holo"
    if re.match(r"^\d+[a-g]$", card_num):
        return "sub_deck"
    return "other"


def main():
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row

    # Get ALL existing card IDs to avoid duplicates
    existing = set()
    for row in conn.execute("SELECT id FROM cards WHERE language='ja'").fetchall():
        existing.add(row["id"])
    print(f"Already have {len(existing)} Japanese cards in DB.")

    # Grab set metadata
    set_meta = {}
    for row in conn.execute(
        "SELECT DISTINCT set_id, set_name, set_series, set_printed_total FROM cards WHERE language='ja'"
    ).fetchall():
        set_meta[row["set_id"]] = dict(row)

    set_ids = fetch_ja_sets()

    total_inserted = 0
    stats = {"nan": 0, "reverse_holo": 0, "sub_deck": 0, "other": 0}
    sets_modified = 0

    for i, set_id in enumerate(set_ids):
        try:
            non_numeric, set_name_en = fetch_non_numeric_ids(set_id)
        except Exception as e:
            print(f"  [{i + 1}/{len(set_ids)}] {set_id}: error: {e}")
            continue

        if not non_numeric:
            if (i + 1) % 50 == 0:
                print(f"  [{i + 1}/{len(set_ids)}] scanned ({total_inserted} inserted so far)")
            time.sleep(0.05)
            continue

        meta = set_meta.get(set_id, {})
        db_set_name = meta.get("set_name") or set_name_en or set_id
        db_series = meta.get("set_series") or ""
        db_printed_total = meta.get("set_printed_total") or 0

        inserted_this_set = 0

        for card_num in non_numeric:
            card_id = f"ja-{set_id}-{card_num}"
            if card_id in existing:
                continue

            category = classify_card_id(card_num)

            # Build image URLs
            img_large = f"{LIMITLESS_CDN}/{set_id}/{set_id}_{card_num}_R_JP_LG.png"
            img_small = f"{LIMITLESS_CDN}/{set_id}/{set_id}_{card_num}_R_JP_SM.png"

            # For reverse holos / sub-deck variants, try to inherit name_en
            # from the base card (e.g. 100r -> 100, 33a -> 33)
            name_en = None
            variant = None
            base_num = None

            if category == "reverse_holo":
                base_num = card_num.rstrip("r")
                variant = "reverse_holo"
            elif category == "sub_deck":
                base_num = card_num.rstrip("abcdefg")
                variant = "sub_deck"

            if base_num:
                # Try to find the base card's English name
                base_row = conn.execute(
                    "SELECT name_en FROM cards WHERE set_id = ? AND number = ? AND language = 'ja' LIMIT 1",
                    (set_id, base_num),
                ).fetchone()
                if base_row and base_row["name_en"]:
                    name_en = base_row["name_en"]

            conn.execute(
                """INSERT OR IGNORE INTO cards (
                    id, name, name_en, number, set_id, set_name,
                    set_series, set_printed_total, supertype, subtypes, hp, types,
                    artist, image_url_small, image_url_large, language, rarity, variant
                ) VALUES (?, '', ?, ?, ?, ?, ?, ?, NULL, '[]', NULL, '[]',
                          NULL, ?, ?, 'ja', NULL, ?)""",
                (
                    card_id,
                    name_en,
                    card_num,
                    set_id,
                    db_set_name,
                    db_series,
                    db_printed_total,
                    img_small,
                    img_large,
                    variant,
                ),
            )
            inserted_this_set += 1
            stats[category] += 1
            existing.add(card_id)

        if inserted_this_set > 0:
            sets_modified += 1
            total_inserted += inserted_this_set
            print(f"  [{i + 1}/{len(set_ids)}] {set_id} ({db_set_name}): +{inserted_this_set} cards")

        if (i + 1) % 50 == 0 and inserted_this_set == 0:
            print(f"  [{i + 1}/{len(set_ids)}] scanned ({total_inserted} inserted so far)")

        time.sleep(0.05)

    conn.commit()
    conn.close()

    print(f"\n{'=' * 60}")
    print(f"Done! Inserted {total_inserted} cards across {sets_modified} sets.")
    print(f"  NAN (unnumbered promos/energies): {stats['nan']}")
    print(f"  Reverse holos (r suffix):         {stats['reverse_holo']}")
    print(f"  Sub-deck variants (a/b suffix):   {stats['sub_deck']}")
    print(f"  Other:                            {stats['other']}")


if __name__ == "__main__":
    main()
