#!/usr/bin/env python3
"""
Cross-reference TCGPlayer SKUs CSV against the cards database to find:
  1. CSV sets with no DB mapping (unmapped sets)
  2. Cards present in the CSV but missing from the DB (per set)
  3. Cards in the DB that have no image and no phash

Usage:
    cd backend && python scripts/verify_card_coverage.py
"""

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
from scripts.cardbuild.normalize import normalize_card_number

CSV_PATH = os.path.join(BACKEND_DIR, "app", "db", "tcgplayer_skus.csv")

# ---------------------------------------------------------------------------
# CSV Set Name -> DB set_id mapping
# None means SKIP (not tracked in our DB or covered elsewhere)
# ---------------------------------------------------------------------------
SET_NAME_TO_ID: dict[str, str | None] = {
    "Alternate Art Promos": None,
    "Aquapolis": "ecard2",
    "Arceus": "pl4",
    "BW Trainer Kit: Excadrill & Zoroark": "bwtke",
    "Base Set": "base1",
    "Base Set (Shadowless)": "bss",
    "Base Set 2": "base4",
    "Battle Academy": "bta",
    "Battle Academy 2022": "ba22",
    "Battle Academy 2024": "ba24",
    "Best of Promos": "bp",
    "Black and White": "bw1",
    "Black and White Promos": "bwp",
    "Blister Exclusives": "ble",
    "Boundaries Crossed": "bw7",
    "Burger King Promos": None,
    "Call of Legends": "col1",
    "Celebrations": "cel25",
    "Celebrations: Classic Collection": "cel25c",
    "Champion's Path": "swsh35",
    "Countdown Calendar Promos": "ccp",
    "Crown Zenith": "swsh12pt5",
    "Crown Zenith: Galarian Gallery": "swsh12pt5gg",
    # Newer CSV exports renamed Crown Zenith with the SWSH prefix
    "SWSH: Crown Zenith": "swsh12pt5",
    "SWSH: Crown Zenith: Galarian Gallery": "swsh12pt5gg",
    "Crystal Guardians": "ex14",
    "DP Trainer Kit: Manaphy & Lucario": None,
    "Dark Explorers": "bw5",
    "Deck Exclusives": "dke",
    "Delta Species": "ex11",
    "Deoxys": "ex8",
    "Detective Pikachu": "det1",
    "Diamond and Pearl": "dp1",
    "Diamond and Pearl Promos": "dpp",
    "Double Crisis": "dc1",
    "Dragon": "ex3",
    "Dragon Frontiers": "ex15",
    "Dragon Majesty": "sm75",
    "Dragon Vault": "dv1",
    "Dragons Exalted": "bw6",
    "EX Battle Stadium": None,
    "EX Trainer Kit 1: Latias & Latios": None,
    "EX Trainer Kit 2: Plusle & Minun": None,
    "Emerald": "ex9",
    "Emerging Powers": "bw2",
    "Expedition": "ecard1",
    "FireRed & LeafGreen": "ex6",
    # Sealed-product-only CSV sets (0 numbered cards), not tracked in DB
    "First Partner Collection 2026": None,
    "First Partner Pack": "fpp",
    "Fossil": "base3",
    "Generations": "g1",
    # Radiant Collection cards are embedded in g1 with RC-prefixed numbers
    "Generations: Radiant Collection": "g1",
    "Great Encounters": "dp4",
    "Gym Challenge": "gym2",
    "Gym Heroes": "gym1",
    "HGSS Promos": "hsp",
    "HGSS Trainer Kit: Gyarados & Raichu": None,
    "HeartGold SoulSilver": "hgss1",
    "Hidden Fates": "sm115",
    "Hidden Fates: Shiny Vault": "sma",
    "Hidden Legends": "ex5",
    "Holon Phantoms": "ex13",
    "Jumbo Cards": None,
    "Jungle": "base2",
    "Kalos Starter Set": "xy0",
    "Kids WB Promos": "kwbp",
    "League & Championship Cards": None,
    "Legend Maker": "ex12",
    "Legendary Collection": "base6",
    "Legendary Treasures": "bw11",
    # Radiant Collection cards are embedded in bw11 with RC-prefixed numbers
    "Legendary Treasures: Radiant Collection": "bw11",
    "Legends Awakened": "dp6",
    "ME01: Mega Evolution": "me1",
    "ME02: Phantasmal Flames": "me2",
    "ME03: Perfect Order": "me3",
    "ME04: Chaos Rising": "me4",
    "ME05: Pitch Black": "me5",
    "ME: 30th Celebration": "me55",
    "ME: 30th Celebration Classic Collection": "me55c",
    "ME: Ascended Heroes": "me2pt5",
    "ME: Mega Evolution Promo": "mep",
    "MEE: Mega Evolution Energies": "mee",
    "Majestic Dawn": "dp5",
    "McDonald's 25th Anniversary Promos": "mcd21",
    "McDonald's Promos 2011": "mcd11",
    "McDonald's Promos 2012": "mcd12",
    "McDonald's Promos 2014": "mcd14",
    "McDonald's Promos 2015": "mcd15",
    "McDonald's Promos 2016": "mcd16",
    "McDonald's Promos 2017": "mcd17",
    "McDonald's Promos 2018": "mcd18",
    "McDonald's Promos 2019": "mcd19",
    "McDonald's Promos 2022": "mcd22",
    "McDonald's Promos 2023": "mcd23",
    "McDonald's Promos 2024": "mcd24",
    "Miscellaneous Cards & Products": "mcap",
    # Sealed-product-only CSV set (0 numbered cards), not tracked in DB
    "My First Battle": None,
    "Mysterious Treasures": "dp2",
    "Neo Destiny": "neo4",
    "Neo Discovery": "neo2",
    "Neo Genesis": "neo1",
    "Neo Revelation": "neo3",
    "Next Destinies": "bw4",
    "Nintendo Promos": "np",
    "Noble Victories": "bw3",
    "POP Series 1": "pop1",
    "POP Series 2": "pop2",
    "POP Series 3": "pop3",
    "POP Series 4": "pop4",
    "POP Series 5": "pop5",
    "POP Series 6": "pop6",
    "POP Series 7": "pop7",
    "POP Series 8": "pop8",
    "POP Series 9": "pop9",
    "Pikachu World Collection Promos": "pwcp",
    "Plasma Blast": "bw10",
    # Sealed-product-only CSV set (0 numbered cards), not tracked in DB
    "Player Placement Trainer Promos": None,
    "Plasma Freeze": "bw9",
    "Plasma Storm": "bw8",
    "Platinum": "pl1",
    "Pokemon GO": "pgo",
    "Power Keepers": "ex16",
    "Prize Pack Series Cards": "ppsc",
    "Professor Program Promos": "ppp",
    "Rising Rivals": "pl2",
    "Ruby and Sapphire": "ex1",
    "Rumble": "ru1",
    "SM - Burning Shadows": "sm3",
    "SM - Celestial Storm": "sm7",
    "SM - Cosmic Eclipse": "sm12",
    "SM - Crimson Invasion": "sm4",
    "SM - Forbidden Light": "sm6",
    "SM - Guardians Rising": "sm2",
    "SM - Lost Thunder": "sm8",
    "SM - Team Up": "sm9",
    "SM - Ultra Prism": "sm5",
    "SM - Unbroken Bonds": "sm10",
    "SM - Unified Minds": "sm11",
    "SM Base Set": "sm1",
    "SM Promos": "smp",
    "SM Trainer Kit: Alolan Sandslash & Alolan Ninetales": "smk2",
    "SM Trainer Kit: Lycanroc & Alolan Raichu": "smk1",
    "SV01: Scarlet & Violet Base Set": "sv1",
    "SV02: Paldea Evolved": "sv2",
    "SV03: Obsidian Flames": "sv3",
    "SV04: Paradox Rift": "sv4",
    "SV05: Temporal Forces": "sv5",
    "SV06: Twilight Masquerade": "sv6",
    "SV07: Stellar Crown": "sv7",
    "SV08: Surging Sparks": "sv8",
    "SV09: Journey Together": "sv9",
    "SV10: Destined Rivals": "sv10",
    "SV: Black Bolt": "zsv10pt5",
    "SV: Paldean Fates": "sv4pt5",
    "SV: Prismatic Evolutions": "sv8pt5",
    "SV: Scarlet & Violet 151": "sv3pt5",
    "SV: Scarlet & Violet Promo Cards": "svp",
    "SV: Shrouded Fable": "sv6pt5",
    "SV: White Flare": "rsv10pt5",
    "SVE: Scarlet & Violet Energies": "sve",
    "SWSH01: Sword & Shield Base Set": "swsh1",
    "SWSH02: Rebel Clash": "swsh2",
    "SWSH03: Darkness Ablaze": "swsh3",
    "SWSH04: Vivid Voltage": "swsh4",
    "SWSH05: Battle Styles": "swsh5",
    "SWSH06: Chilling Reign": "swsh6",
    "SWSH07: Evolving Skies": "swsh7",
    "SWSH08: Fusion Strike": "swsh8",
    "SWSH09: Brilliant Stars": "swsh9",
    "SWSH09: Brilliant Stars Trainer Gallery": "swsh9tg",
    "SWSH10: Astral Radiance": "swsh10",
    "SWSH10: Astral Radiance Trainer Gallery": "swsh10tg",
    "SWSH11: Lost Origin": "swsh11",
    "SWSH11: Lost Origin Trainer Gallery": "swsh11tg",
    "SWSH12: Silver Tempest": "swsh12",
    "SWSH12: Silver Tempest Trainer Gallery": "swsh12tg",
    "SWSH: Sword & Shield Promo Cards": "swshp",
    "Sandstorm": "ex2",
    "Secret Wonders": "dp3",
    "Shining Fates": "swsh45",
    "Shining Fates: Shiny Vault": "swsh45sv",
    "Shining Legends": "sm35",
    "Skyridge": "ecard3",
    # Southern Islands: DB has both 'si' and 'si1' with identical cards.
    # We use 'si1' as the primary; 'si' is a duplicate in the DB.
    "Southern Islands": "si1",
    "Stormfront": "dp7",
    "Supreme Victors": "pl3",
    "Team Magma vs Team Aqua": "ex4",
    "Team Rocket": "base5",
    "Team Rocket Returns": "ex7",
    "Trading Card Game Classic": None,
    "Trick or Trade BOOster Bundle": "ttbb",
    "Trick or Trade BOOster Bundle 2023": "ttbb23",
    "Trick or Trade BOOster Bundle 2024": "ttbb24",
    "Triumphant": "hgss4",
    "Undaunted": "hgss3",
    "Unleashed": "hgss2",
    "Unseen Forces": "ex10",
    "WoTC Promo": "basep",
    "World Championship Decks": "wcd",
    "XY - Ancient Origins": "xy7",
    "XY - BREAKpoint": "xy9",
    "XY - BREAKthrough": "xy8",
    "XY - Evolutions": "xy12",
    "XY - Fates Collide": "xy10",
    "XY - Flashfire": "xy2",
    "XY - Furious Fists": "xy3",
    "XY - Phantom Forces": "xy4",
    "XY - Primal Clash": "xy5",
    "XY - Roaring Skies": "xy6",
    "XY - Steam Siege": "xy11",
    "XY Base Set": "xy1",
    "XY Promos": "xyp",
    "XY Trainer Kit: Bisharp & Wigglytuff": None,
    "XY Trainer Kit: Latias & Latios": None,
    "XY Trainer Kit: Pikachu Libre & Suicune": None,
    "XY Trainer Kit: Sylveon & Noivern": None,
    "e-Reader Sample Cards": "sample",
}

# normalize_card_number (and its KEEP_FULL_NUMBER_SETS) moved to
# scripts/cardbuild/normalize.py; imported above.


def load_csv_cards(
    csv_path: str,
) -> tuple[
    dict[str, set[str]],  # set_name -> set of normalized card numbers
    set[str],  # all set names found
]:
    """Read the CSV and deduplicate cards by (set_name, normalized_number).

    Variant names in parentheses are ignored for deduplication purposes.
    """
    set_cards: dict[str, set[str]] = {}
    all_set_names: set[str] = set()

    with open(csv_path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            set_name = row["Set Name"].strip()
            raw_number = row["Number"].strip()

            all_set_names.add(set_name)

            if not raw_number:
                continue

            # Look up the set_id for normalization purposes
            set_id = SET_NAME_TO_ID.get(set_name)

            norm_number = normalize_card_number(raw_number, set_id)

            if set_name not in set_cards:
                set_cards[set_name] = set()
            set_cards[set_name].add(norm_number)

    return set_cards, all_set_names


_ALPHA_PREFIX_RE = re.compile(r"^[A-Za-z]+0*")


def _db_number_variants(number: str, set_id: str) -> set[str]:
    """All comparable forms of a DB number, mirroring the CSV normalization.

    DB numbers may keep a /total suffix (collision sets like ppsc/ble), be
    zero-padded ("009"), or carry a set prefix the CSV omits ("BW12" vs "12").
    """
    variants = {number, normalize_card_number(number, set_id)}
    stripped = _ALPHA_PREFIX_RE.sub("", number.split("/")[0].strip())
    if stripped and stripped != number:
        if stripped.isdigit():
            stripped = str(int(stripped))
        variants.add(stripped)
    return variants


def load_db_cards(db_path: str) -> dict[str, set[str]]:
    """Load all English cards from the DB, grouped by set_id -> set of numbers."""
    conn = base.connect(Path(db_path), create_parent=False)
    cursor = conn.execute("SELECT set_id, number FROM cards WHERE language = 'en'")
    set_cards: dict[str, set[str]] = {}
    for set_id, number in cursor:
        if set_id not in set_cards:
            set_cards[set_id] = set()
        set_cards[set_id].add(number)
    conn.close()
    return set_cards


def load_db_cards_without_images(db_path: str) -> list[tuple[str, str, str, str]]:
    """Find cards with no image AND no phash.

    Returns list of (id, name, number, set_id).
    """
    conn = base.connect(Path(db_path), create_parent=False)
    cursor = conn.execute(
        """
        SELECT id, name, number, set_id
        FROM cards
        WHERE language = 'en'
          AND (image_url_small IS NULL OR image_url_small = '')
          AND (phash IS NULL OR phash = '')
        ORDER BY set_id, CAST(number AS INTEGER), number
        """
    )
    results = cursor.fetchall()
    conn.close()
    return results


def main() -> None:
    if not os.path.exists(CSV_PATH):
        print(f"ERROR: CSV file not found: {CSV_PATH}")
        sys.exit(1)
    if not os.path.exists(DB_PATH):
        print(f"ERROR: Database not found: {DB_PATH}")
        sys.exit(1)

    print("=" * 70)
    print("  CARD COVERAGE VERIFICATION REPORT")
    print("=" * 70)
    print()

    # Load data
    print("Loading CSV data...")
    csv_cards, all_csv_sets = load_csv_cards(CSV_PATH)
    print(f"  CSV: {sum(len(v) for v in csv_cards.values())} unique cards across {len(all_csv_sets)} sets")

    print("Loading DB data...")
    db_cards = load_db_cards(DB_PATH)
    print(f"  DB:  {sum(len(v) for v in db_cards.values())} unique English cards across {len(db_cards)} sets")
    print()

    # -----------------------------------------------------------------------
    # 1. Unmapped sets (in CSV but not in our mapping at all)
    # -----------------------------------------------------------------------
    print("-" * 70)
    print("  1. UNMAPPED SETS (in CSV but not in the mapping)")
    print("-" * 70)
    unmapped_sets = []
    for set_name in sorted(all_csv_sets):
        if set_name not in SET_NAME_TO_ID:
            card_count = len(csv_cards.get(set_name, set()))
            unmapped_sets.append((set_name, card_count))

    if unmapped_sets:
        for set_name, count in unmapped_sets:
            print(f"  [UNMAPPED] {set_name} ({count} unique cards)")
    else:
        print("  None -- all CSV sets have a mapping entry.")
    print()

    # Also report skipped sets for reference
    skipped_sets = []
    for set_name in sorted(all_csv_sets):
        if set_name in SET_NAME_TO_ID and SET_NAME_TO_ID[set_name] is None:
            card_count = len(csv_cards.get(set_name, set()))
            skipped_sets.append((set_name, card_count))

    if skipped_sets:
        print("  Skipped sets (intentionally excluded):")
        for set_name, count in skipped_sets:
            print(f"    [SKIP] {set_name} ({count} cards)")
        print()

    # -----------------------------------------------------------------------
    # 2. Missing cards (in CSV but not in DB)
    # -----------------------------------------------------------------------
    print("-" * 70)
    print("  2. MISSING CARDS (in CSV but not in DB)")
    print("-" * 70)

    total_csv_mapped = 0
    total_missing = 0
    sets_with_missing = 0
    missing_by_set: list[tuple[str, str, list[str]]] = []

    for csv_set_name in sorted(csv_cards.keys()):
        set_id = SET_NAME_TO_ID.get(csv_set_name)

        # Skip unmapped or intentionally skipped sets
        if set_id is None:
            continue

        csv_numbers = csv_cards[csv_set_name]
        db_numbers = db_cards.get(set_id, set())
        total_csv_mapped += len(csv_numbers)

        # Compare against every form a DB number can take (raw, normalized,
        # prefix-stripped) so format differences don't read as missing cards.
        db_comparable: set[str] = set()
        for db_number in db_numbers:
            db_comparable |= _db_number_variants(db_number, set_id)

        missing = sorted(csv_numbers - db_comparable, key=_sort_key)

        if missing:
            sets_with_missing += 1
            total_missing += len(missing)
            missing_by_set.append((csv_set_name, set_id, missing))

    if missing_by_set:
        for csv_set_name, set_id, missing in missing_by_set:
            csv_count = len(csv_cards[csv_set_name])
            db_count = len(db_cards.get(set_id, set()))
            print(f"\n  {csv_set_name} (DB: {set_id}) -- CSV: {csv_count}, DB: {db_count}, Missing: {len(missing)}")
            # Show missing numbers, grouping long lists
            if len(missing) <= 20:
                for num in missing:
                    print(f"    - {num}")
            else:
                # Show first 10, then summarize
                for num in missing[:10]:
                    print(f"    - {num}")
                print(f"    ... and {len(missing) - 10} more")
    else:
        print("  None -- all mapped CSV cards are present in the DB.")
    print()

    # -----------------------------------------------------------------------
    # 3. Cards without images (no image_url_small AND no phash)
    # -----------------------------------------------------------------------
    print("-" * 70)
    print("  3. CARDS WITHOUT IMAGES OR PHASH")
    print("-" * 70)

    no_image_cards = load_db_cards_without_images(DB_PATH)
    if no_image_cards:
        # Group by set_id
        by_set: dict[str, list[tuple[str, str, str]]] = {}
        for card_id, name, number, set_id in no_image_cards:
            if set_id not in by_set:
                by_set[set_id] = []
            by_set[set_id].append((card_id, name, number))

        for set_id in sorted(by_set.keys()):
            cards = by_set[set_id]
            print(f"\n  Set: {set_id} ({len(cards)} cards without images)")
            if len(cards) <= 15:
                for card_id, name, number in cards:
                    print(f"    - #{number} {name} ({card_id})")
            else:
                for card_id, name, number in cards[:10]:
                    print(f"    - #{number} {name} ({card_id})")
                print(f"    ... and {len(cards) - 10} more")
    else:
        print("  None -- all DB cards have an image or phash.")
    print()

    # -----------------------------------------------------------------------
    # Summary
    # -----------------------------------------------------------------------
    print("=" * 70)
    print("  SUMMARY")
    print("=" * 70)

    mapped_set_count = sum(1 for s in all_csv_sets if SET_NAME_TO_ID.get(s) is not None)

    print(f"  CSV sets total:         {len(all_csv_sets)}")
    print(f"  CSV sets mapped to DB:  {mapped_set_count}")
    print(f"  CSV sets skipped:       {len(skipped_sets)}")
    print(f"  CSV sets unmapped:      {len(unmapped_sets)}")
    print()
    print(f"  CSV cards (mapped):     {total_csv_mapped}")
    print(f"  Missing from DB:        {total_missing}")
    if total_csv_mapped > 0:
        coverage = (1 - total_missing / total_csv_mapped) * 100
        print(f"  Coverage:               {coverage:.1f}%")
    print()
    print(f"  DB cards without image: {len(no_image_cards)}")
    print(f"  Sets with missing cards: {sets_with_missing}")
    print()
    print("=" * 70)


def _sort_key(num: str) -> tuple[str, int, str]:
    """Sort key for card numbers: prefix, numeric part, suffix."""
    m = re.match(r"^([A-Za-z]*)(\d+)(.*)", num)
    if m:
        return (m.group(1), int(m.group(2)), m.group(3))
    return (num, 0, "")


if __name__ == "__main__":
    main()
