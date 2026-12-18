#!/usr/bin/env python3
"""
One-time backfill script: find and insert all Japanese basic energy cards
that were missed by the Limitless scraper (which only captured numeric IDs).

Scrapes each Japanese set page on Limitless for non-numeric card identifiers
(single-letter codes like D, F, G, L, M, P, R, W) and inserts them into
the database using the three-letter printed code (LIG, FIR, GRA, etc.).
"""

import re
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.db.database import DB_PATH
from scripts.cardbuild.limitless import LIMITLESS_BASE, LIMITLESS_CDN, limitless_get

# Limitless single-letter code -> (printed 3-letter code, Japanese name, English name, energy type)
ENERGY_SINGLE_LETTER = {
    "G": ("GRA", "基本草エネルギー", "Basic Grass Energy", "Grass"),
    "R": ("FIR", "基本炎エネルギー", "Basic Fire Energy", "Fire"),
    "W": ("WAT", "基本水エネルギー", "Basic Water Energy", "Water"),
    "L": ("LIG", "基本雷エネルギー", "Basic Lightning Energy", "Lightning"),
    "P": ("PSY", "基本超エネルギー", "Basic Psychic Energy", "Psychic"),
    "F": ("FIG", "基本闘エネルギー", "Basic Fighting Energy", "Fighting"),
    "D": ("DAR", "基本悪エネルギー", "Basic Darkness Energy", "Darkness"),
    "M": ("MET", "基本鋼エネルギー", "Basic Metal Energy", "Metal"),
    "Y": ("FAI", "基本フェアリーエネルギー", "Basic Fairy Energy", "Fairy"),
}

# Also handle three-letter codes directly (in case some sets use them)
ENERGY_THREE_LETTER = {
    "LIG": ("LIG", "基本雷エネルギー", "Basic Lightning Energy", "Lightning"),
    "GRA": ("GRA", "基本草エネルギー", "Basic Grass Energy", "Grass"),
    "FIR": ("FIR", "基本炎エネルギー", "Basic Fire Energy", "Fire"),
    "WAT": ("WAT", "基本水エネルギー", "Basic Water Energy", "Water"),
    "PSY": ("PSY", "基本超エネルギー", "Basic Psychic Energy", "Psychic"),
    "FIG": ("FIG", "基本闘エネルギー", "Basic Fighting Energy", "Fighting"),
    "DAR": ("DAR", "基本悪エネルギー", "Basic Darkness Energy", "Darkness"),
    "MET": ("MET", "基本鋼エネルギー", "Basic Metal Energy", "Metal"),
    "FAI": ("FAI", "基本フェアリーエネルギー", "Basic Fairy Energy", "Fairy"),
}

# Combine all known energy codes
ALL_ENERGY_CODES = {**ENERGY_SINGLE_LETTER, **ENERGY_THREE_LETTER}
# Lowercase single-letter variants (SP4 uses lowercase: l, p, r, w)
for letter in list(ENERGY_SINGLE_LETTER.keys()):
    ALL_ENERGY_CODES[letter.lower()] = ENERGY_SINGLE_LETTER[letter]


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

    return non_numeric, set_name_en


def main():
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row

    # Get existing card IDs to avoid duplicates (check both 3-letter and 1-letter forms)
    existing = set()
    for row in conn.execute("SELECT id FROM cards WHERE language='ja'").fetchall():
        existing.add(row["id"])
    print(f"Already have {len(existing)} Japanese cards in DB.")

    # Grab set metadata for sets we already know about
    set_meta = {}
    for row in conn.execute(
        "SELECT DISTINCT set_id, set_name, set_series, set_printed_total FROM cards WHERE language='ja'"
    ).fetchall():
        set_meta[row["set_id"]] = dict(row)

    set_ids = fetch_ja_sets()

    total_inserted = 0
    sets_with_energies = 0
    unknown_ids_all: dict[str, list[str]] = {}

    for i, set_id in enumerate(set_ids):
        try:
            non_numeric, set_name_en = fetch_non_numeric_ids(set_id)
        except Exception as e:
            print(f"  [{i + 1}/{len(set_ids)}] {set_id}: error: {e}")
            continue

        if not non_numeric:
            if (i + 1) % 50 == 0:
                print(f"  [{i + 1}/{len(set_ids)}] scanned ({total_inserted} cards inserted so far)")
            time.sleep(0.05)
            continue

        # Split into energy IDs and unknown IDs
        energy_ids = [x for x in non_numeric if x in ALL_ENERGY_CODES]
        other_ids = [x for x in non_numeric if x not in ALL_ENERGY_CODES]

        if other_ids:
            unknown_ids_all[set_id] = other_ids

        if not energy_ids:
            time.sleep(0.05)
            continue

        # Get set metadata
        meta = set_meta.get(set_id, {})
        db_set_name = meta.get("set_name") or set_name_en or set_id
        db_series = meta.get("set_series") or ""
        db_printed_total = meta.get("set_printed_total") or 0

        inserted_this_set = 0
        for limitless_code in energy_ids:
            printed_code, ja_name, en_name, energy_type = ALL_ENERGY_CODES[limitless_code]

            # Use printed 3-letter code for card ID
            card_id = f"ja-{set_id}-{printed_code}"
            if card_id in existing:
                continue

            # Build Limitless CDN image URLs using the Limitless code
            img_large = f"{LIMITLESS_CDN}/{set_id}/{set_id}_{limitless_code}_R_JP_LG.png"
            img_small = f"{LIMITLESS_CDN}/{set_id}/{set_id}_{limitless_code}_R_JP_SM.png"

            conn.execute(
                """INSERT OR IGNORE INTO cards (
                    id, name, name_en, number, set_id, set_name,
                    set_series, set_printed_total, supertype, subtypes, hp, types,
                    artist, image_url_small, image_url_large, language, rarity
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Energy', '["Basic"]', NULL,
                          ?, NULL, ?, ?, 'ja', NULL)""",
                (
                    card_id,
                    ja_name,
                    en_name,
                    printed_code,
                    set_id,
                    db_set_name,
                    db_series,
                    db_printed_total,
                    f'["{energy_type}"]',
                    img_small,
                    img_large,
                ),
            )
            inserted_this_set += 1
            existing.add(card_id)

        if inserted_this_set > 0:
            sets_with_energies += 1
            total_inserted += inserted_this_set
            print(f"  [{i + 1}/{len(set_ids)}] {set_id} ({db_set_name}): +{inserted_this_set} energy cards")

        time.sleep(0.05)

    conn.commit()
    conn.close()

    print(f"\n{'=' * 60}")
    print(f"Done! Inserted {total_inserted} energy cards across {sets_with_energies} sets.")

    if unknown_ids_all:
        print(f"\nSets with unknown non-numeric IDs ({len(unknown_ids_all)} sets):")
        for sid, ids in sorted(unknown_ids_all.items()):
            # Summarize: show count of NAN-prefixed vs other
            nan_count = sum(1 for x in ids if x.upper().startswith("NAN"))
            suffix_count = sum(1 for x in ids if re.match(r"^\d+[a-z]$", x))
            other = [x for x in ids if not x.upper().startswith("NAN") and not re.match(r"^\d+[a-z]$", x)]
            parts = []
            if nan_count:
                parts.append(f"{nan_count} NAN-prefixed")
            if suffix_count:
                parts.append(f"{suffix_count} number+suffix variants")
            if other:
                parts.append(f"other: {other}")
            print(f"  {sid}: {', '.join(parts)}")


if __name__ == "__main__":
    main()
