#!/usr/bin/env python3
"""
Audit Japanese cards with missing English names (name_en) and optionally
reconcile them against the Japanese TCGPlayer SKU CSV.

Usage:
    cd backend && python scripts/audit_ja_name_en.py            # report only
    cd backend && python scripts/audit_ja_name_en.py --apply    # backfill from CSV
"""

import argparse
import csv
import os
import re
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, BACKEND_DIR)

from app.db import base
from app.db.database import DB_PATH

JA_CSV_PATH = os.path.join(BACKEND_DIR, "app", "db", "tcgplayer_skus_ja.csv")

# ---------------------------------------------------------------------------
# Number normalization
# ---------------------------------------------------------------------------


def _normalize_number(raw: str) -> str:
    """Normalize a card number for matching.

    CSV uses '063/165' or '118/XY-P'; DB uses '063' or '1' or '118'.
    Strip the /suffix, strip leading zeros, lowercase.
    """
    # Take everything before '/' if present
    num = raw.split("/")[0].strip()
    # Strip leading zeros but keep at least one digit
    num = num.lstrip("0") or "0"
    return num.lower()


def _extract_card_name(product_name: str) -> str:
    """Extract the card name from a TCGPlayer Product Name field.

    Some entries have a number suffix like 'Acro Bike - 118/XY-P'.
    Strip that off to get the clean card name.
    """
    # Match ' - NNN/XXX' or ' - NNN' at end of string
    cleaned = re.sub(r"\s+-\s+\d+[a-zA-Z]?(?:/[\w-]+)?\s*$", "", product_name)
    return cleaned.strip()


# ---------------------------------------------------------------------------
# CSV set name -> DB set_id mapping
# ---------------------------------------------------------------------------


def _parse_set_prefix(csv_set_name: str) -> str | None:
    """Try to extract a set code prefix from a CSV set name.

    Many CSV set names start with a code prefix like 'SV2a:', 'SM-P:', 'S4a:'.
    """
    m = re.match(r"^([A-Za-z0-9+_-]+):\s", csv_set_name)
    if m:
        return m.group(1)
    return None


# Explicit overrides for CSV set names that don't follow the prefix pattern
# or where the prefix doesn't match the DB set_id.
_CSV_SET_NAME_TO_DB_ID: dict[str, str | None] = {
    # None = skip (not tracked in our DB)
    "10th Movie Commemoration Set": None,
    "11th Movie Commemoration Set": None,
    "64 Mario Stadium Best Photo Contest": None,
    "ADV Expansion Pack": None,
    "Awakening Legends": None,
    "Base Expansion Pack": None,
    "Challenge from the Darkness": None,
    "Champion Road": None,
    "Clash of the Blue Sky": None,
    "Crossing the Ruins...": None,
    "Dragon Selection": None,
    "EX Battle Boost": "EBB",
    "Elementary School Competition": None,
    "Entry Pack": None,
    "Entry Pack '08": None,
    "Everyone's Exciting Battle": "WAK",
    "Expansion Pack": None,
    "Expansion Pack (No Rarity)": None,
    "Flight of Legends": None,
    "GX Battle Boost": "SM4p",
    "Gym Challenge": None,
    "How I Became a Pokemon Card": None,
    "Leaders' Stadium": "PMCG5",
    "Miracle Crystal": None,
    "Miracle of the Desert": None,
    "Mirage Forest": None,
    "Mysterious Mountains": None,
    "Mystery of the Fossils": None,
    "Offense and Defense of the Furthest Ends": None,
    "Pokemon Jungle": None,
    "Pokemon VS": "VS1",
    "Pokemon Web": None,
    "Rulers of the Heavens": None,
    "Shiny Collection": None,
    "Southern Island": None,
    "Split Earth": None,
    "Undone Seal": None,
    "World Champions Pack": None,
    "Battle Academy": "SVI",
    "Battle Road": None,
    "Holon Research Tower": None,
    "Holon Phantom": None,
    "Intense Fight in the Destroyed Sky": None,
    "Limited Collection Master Battle Set": None,
    "Melee! Pokemon Scramble": None,
    "Scarlet & Violet Energies": None,
    "Special Box Collections": None,
    "Start Deck 100 Battle Collection": "MC",
    # Prefix-based mappings that need correction
    "SM: The Best of XY": "XY",
    "SM0: Pikachu's New Friends": None,
}


def _resolve_csv_set_to_db_id(
    csv_set_name: str,
    db_set_ids: set[str],
    db_name_to_id: dict[str, str] | None = None,
) -> str | None:
    """Resolve a CSV set name to a DB set_id, or None if unmapped/skipped."""
    # 1. Check explicit overrides
    if csv_set_name in _CSV_SET_NAME_TO_DB_ID:
        return _CSV_SET_NAME_TO_DB_ID[csv_set_name]

    # 2. Try extracting prefix code (e.g. 'SV2a' from 'SV2a: Pokemon Card 151')
    prefix = _parse_set_prefix(csv_set_name)
    if prefix:
        # Direct case-sensitive match
        if prefix in db_set_ids:
            return prefix
        # Try common transformations:
        # CSV 'SM-P' -> DB 'SMP', CSV 'XY-P' -> DB 'XYP', CSV 'S-P' -> DB 'SP'
        nodash = prefix.replace("-", "")
        if nodash in db_set_ids:
            return nodash
        # CSV 'sm1+' -> DB 'SM1p' style (some use + for p)
        plus_to_p = prefix.replace("+", "p")
        if plus_to_p in db_set_ids:
            return plus_to_p
        # CSV lowercase prefixes like 'smA' -> DB 'SMA'
        upper = prefix.upper()
        if upper in db_set_ids:
            return upper

    # 3. Try matching the CSV set name (or suffix after ':') against DB set_name
    if db_name_to_id:
        csv_lower = csv_set_name.lower()
        if csv_lower in db_name_to_id:
            return db_name_to_id[csv_lower]
        # Try the part after the colon: 'BW1: Black Collection' -> 'Black Collection'
        if ": " in csv_set_name:
            suffix = csv_set_name.split(": ", 1)[1].strip().lower()
            if suffix in db_name_to_id:
                return db_name_to_id[suffix]

    return None  # unmapped


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------


def load_db_missing(db_path: str) -> dict[str, dict]:
    """Load Japanese cards missing name_en, keyed by (set_id, normalized_number)."""
    conn = base.connect(Path(db_path), create_parent=False)
    rows = conn.execute(
        "SELECT id, name, name_en, number, set_id, set_name, "
        "       supertype, national_pokedex_numbers "
        "FROM cards "
        "WHERE language = 'ja' AND (name_en IS NULL OR name_en = '')"
    ).fetchall()
    conn.close()

    cards: dict[str, dict] = {}
    for r in rows:
        card = dict(r)
        norm_num = _normalize_number(card["number"] or "")
        card["_norm_number"] = norm_num
        # Key by set_id + normalized number for matching
        key = f"{card['set_id']}|{norm_num}"
        # Some sets have duplicate numbers (different variants); keep first
        if key not in cards:
            cards[key] = card
    return cards


def load_db_set_ids(db_path: str) -> tuple[set[str], dict[str, str]]:
    """Load all distinct set_ids and set_name->set_id mapping for Japanese cards."""
    conn = base.connect(Path(db_path), create_parent=False)
    rows = conn.execute("SELECT DISTINCT set_id, set_name FROM cards WHERE language = 'ja'").fetchall()
    conn.close()
    ids = {r[0] for r in rows}
    # Build lowercase name -> set_id mapping
    name_to_id: dict[str, str] = {}
    for r in rows:
        if r[1]:
            name_to_id[r[1].lower()] = r[0]
    return ids, name_to_id


def load_csv_cards(csv_path: str) -> dict[str, dict]:
    """Load unique cards from JA TCGPlayer CSV.

    Returns dict keyed by (csv_set_name, normalized_number) -> row dict.
    Only keeps Near Mint entries (one per card).
    """
    cards: dict[str, dict] = {}
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            condition = row.get("Condition", "")
            if "Near Mint" not in condition:
                continue
            sn = row.get("Set Name", "")
            num_raw = row.get("Number", "")
            pn = row.get("Product Name", "")
            norm_num = _normalize_number(num_raw) if num_raw else ""
            key = f"{sn}|{norm_num}"
            if key not in cards:
                cards[key] = {
                    "set_name": sn,
                    "product_name": pn,
                    "number": num_raw,
                    "norm_number": norm_num,
                    "card_name": _extract_card_name(pn),
                }
    return cards


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def print_missing_report(db_path: str) -> dict[str, list[dict]]:
    """Print a report of Japanese cards missing name_en, grouped by set."""
    conn = base.connect(Path(db_path), create_parent=False)

    # Summary stats
    total_ja = conn.execute("SELECT COUNT(*) FROM cards WHERE language = 'ja'").fetchone()[0]
    missing_count = conn.execute(
        "SELECT COUNT(*) FROM cards WHERE language = 'ja' AND (name_en IS NULL OR name_en = '')"
    ).fetchone()[0]

    print("=" * 70)
    print("JAPANESE CARD name_en AUDIT")
    print("=" * 70)
    print(f"Total Japanese cards:   {total_ja:,}")
    print(f"Missing name_en:        {missing_count:,}")
    print(f"Coverage:               {(1 - missing_count / total_ja) * 100:.1f}%")
    print()

    # By-set breakdown
    rows = conn.execute(
        "SELECT set_id, set_name, "
        "  COUNT(*) as total, "
        "  COUNT(CASE WHEN name_en IS NULL OR name_en = '' THEN 1 END) as missing "
        "FROM cards WHERE language = 'ja' "
        "GROUP BY set_id "
        "HAVING missing > 0 "
        "ORDER BY missing DESC"
    ).fetchall()

    print(f"{'Set ID':<10} {'Set Name':<45} {'Miss':>5} {'Total':>6} {'Cov%':>6}")
    print("-" * 75)
    for r in rows:
        cov = (1 - r["missing"] / r["total"]) * 100
        name = (r["set_name"] or "???")[:44]
        print(f"{r['set_id']:<10} {name:<45} {r['missing']:>5} {r['total']:>6} {cov:>5.1f}%")

    # Load individual missing cards for return
    missing_rows = conn.execute(
        "SELECT id, name, number, set_id, set_name, supertype "
        "FROM cards "
        "WHERE language = 'ja' AND (name_en IS NULL OR name_en = '') "
        "ORDER BY set_id, CAST(number AS INTEGER)"
    ).fetchall()
    conn.close()

    by_set: dict[str, list[dict]] = {}
    for r in missing_rows:
        d = dict(r)
        by_set.setdefault(d["set_id"], []).append(d)

    print()
    return by_set


# ---------------------------------------------------------------------------
# CSV reconciliation
# ---------------------------------------------------------------------------


def reconcile(
    db_path: str,
    csv_path: str,
    apply: bool = False,
) -> None:
    """Cross-reference missing name_en cards against JA TCGPlayer CSV."""

    if not os.path.exists(csv_path):
        print(f"\nCSV not found: {csv_path}")
        return

    print()
    print("=" * 70)
    print("TCGPlayer JAPANESE CSV RECONCILIATION")
    print("=" * 70)

    # Load CSV
    csv_cards = load_csv_cards(csv_path)
    if not csv_cards:
        print("CSV has no data rows. Nothing to reconcile.")
        return
    print(f"CSV unique cards (NM):  {len(csv_cards):,}")

    # Load DB data
    db_set_ids, db_name_to_id = load_db_set_ids(db_path)
    missing_cards = load_db_missing(db_path)
    print(f"DB cards missing name_en: {len(missing_cards):,}")

    # Build CSV set_name -> DB set_id mapping
    csv_set_names = {c["set_name"] for c in csv_cards.values()}
    set_mapping: dict[str, str | None] = {}
    unmapped_sets: list[str] = []

    for csn in sorted(csv_set_names):
        db_id = _resolve_csv_set_to_db_id(csn, db_set_ids, db_name_to_id)
        set_mapping[csn] = db_id
        if db_id is None and csn not in _CSV_SET_NAME_TO_DB_ID:
            unmapped_sets.append(csn)

    mapped_count = sum(1 for v in set_mapping.values() if v is not None)
    skipped_count = sum(1 for csn, v in set_mapping.items() if v is None and csn in _CSV_SET_NAME_TO_DB_ID)
    print(f"CSV sets mapped to DB:  {mapped_count}")
    print(f"CSV sets skipped:       {skipped_count}")
    print(f"CSV sets unmapped:      {len(unmapped_sets)}")

    # Try to match CSV cards to missing DB cards
    matched = []

    for _csv_key, csv_card in csv_cards.items():
        csv_set = csv_card["set_name"]
        db_set_id = set_mapping.get(csv_set)
        if db_set_id is None:
            continue

        norm_num = csv_card["norm_number"]
        if not norm_num:
            continue

        db_key = f"{db_set_id}|{norm_num}"
        db_card = missing_cards.get(db_key)
        if db_card:
            card_name = csv_card["card_name"]
            if card_name:
                matched.append(
                    {
                        "card_id": db_card["id"],
                        "set_id": db_set_id,
                        "number": db_card["number"],
                        "ja_name": db_card["name"] or "",
                        "new_name_en": card_name,
                    }
                )

    print()
    print(f"Matches found:          {len(matched)}")
    print()

    if matched:
        # Show sample
        print(f"{'Card ID':<25} {'#':>5}  {'JA Name':<20} -> {'English Name'}")
        print("-" * 85)
        for m in matched[:25]:
            ja = (m["ja_name"] or "")[:19]
            print(f"{m['card_id']:<25} {m['number']:>5}  {ja:<20} -> {m['new_name_en']}")
        if len(matched) > 25:
            print(f"  ... and {len(matched) - 25} more")
        print()

    # Apply updates
    if apply and matched:
        conn = base.connect(Path(db_path), create_parent=False)
        updated = 0
        for m in matched:
            conn.execute(
                "UPDATE cards SET name_en = ? WHERE id = ? AND (name_en IS NULL OR name_en = '')",
                (m["new_name_en"], m["card_id"]),
            )
            updated += 1
        conn.commit()
        conn.close()
        print(f"Updated {updated:,} cards with English names from CSV.")
    elif apply and not matched:
        print("No matches to apply.")
    elif matched:
        print(f"Dry run: would update {len(matched):,} cards. Use --apply to write.")

    # Report unmapped sets
    if unmapped_sets:
        print()
        print("-" * 70)
        print(f"UNMAPPED CSV SETS ({len(unmapped_sets)}):")
        print("Add these to _CSV_SET_NAME_TO_DB_ID in this script if they")
        print("correspond to sets in the DB, or map to None to skip them.")
        print("-" * 70)
        for s in unmapped_sets[:40]:
            print(f"  {s!r},")
        if len(unmapped_sets) > 40:
            print(f"  ... and {len(unmapped_sets) - 40} more")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Audit Japanese cards with missing English names and reconcile against the Japanese TCGPlayer CSV."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write matched English names to the database (default: dry run)",
    )
    args = parser.parse_args()

    if not os.path.exists(DB_PATH):
        print(f"Database not found: {DB_PATH}", file=sys.stderr)
        sys.exit(1)

    # Part 1: Audit report
    print_missing_report(DB_PATH)

    # Part 2: CSV reconciliation
    reconcile(DB_PATH, JA_CSV_PATH, apply=args.apply)


if __name__ == "__main__":
    main()
