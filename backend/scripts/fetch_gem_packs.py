#!/usr/bin/env python3
"""Seed the Simplified-Chinese Gem Pack sets (CBB1C-CBB5C) in cards.db.

Set membership and every collector number come from Cryst's Card Database
(tcg.mik.moe) through scripts/cardbuild/mik.py, which is keyed by the number
printed on the card. Everything written here is joined on that number.

Why number-keyed. The original seeder paired a scraped pokipair gallery against
a hardcoded species list **by position**, and every Chinese card incident in
this repo came out of that pairing:

  * Vol. 4 — the gallery sorts by filename and the metadata by number, and the
    two orderings drift, so rows pointed at other cards' artwork (the row named
    "Chatot" carried a Probopass image) and the whole set's hashes were computed
    from the wrong art. Repaired from the numbers read off all 191 card faces;
    that mapping survives as scripts/assets/cbb4c_image_fix_map.json and is now
    only cross-validation history (--verify-legacy-map).
  * Vol. 5 — the gallery repeats one image, so everything after it shifted by
    one place and rows described cards they did not hold (a Raboot filed as an
    Energy). The row holding the repeat is ch-CBB5C-101, retired below.
  * Vol. 1 / Vol. 2 — the galleries stop at the last Pokemon, so the Trainer and
    Energy tails fell off the end of the images and were inserted imageless and
    half-named. Their real names, read off the card faces against pokecottage's
    number-keyed gallery, are EXPLICIT_NAMES.
  * Vol. 2 also gained an eleven-card Pikachu sub-series the printed 140-card
    set does not contain; the tail images were draped over it, duplicating the
    real Trainers and Energies. Those rows are the ch-CBB2C-131..141 entries in
    RETIRED_CARD_IDS.

Invariants this script holds:

  * The roster defines membership and `number`. Parity mismatches are reported
    and fail the run; nothing is guessed.
  * Writes are fill-only. An existing row's name/name_en/rarity/image_url_* are
    never overwritten, only filled when NULL, so every past and future hand
    repair survives every rerun. Only --repoint changes a URL.
  * Ids come from the DB's number->id map and are allocated, never recomputed:
    session rows reference ch-* ids.
  * Any write that changes image_url_large clears the hash columns and the
    cached PNG in the same transaction, so compute_all_hashes refills from the
    new art (see clear_derived_art).

Usage:
    python -m scripts.fetch_gem_packs --dry-run
    python -m scripts.fetch_gem_packs --sets CBB3C
    python -m scripts.fetch_gem_packs --repoint ch-CBB4C-044 ch-CBB4C-045
    python -m scripts.fetch_gem_packs --verify [--verify-legacy-map]
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path

import imagehash
import requests
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.db.database import get_connection
from scripts.cardbuild import mik
from scripts.cardbuild.image_hash import compute_artwork_phash

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "PokemonCardLister/1.0"})

IMAGES_DIR = Path(__file__).resolve().parent.parent / "data" / "card_images"
LEGACY_CBB4C_MAP = Path(__file__).resolve().parent / "assets" / "cbb4c_image_fix_map.json"

# Everything derived from a card's artwork. Cleared together whenever the art a
# row points at changes.
HASH_COLUMNS = (
    "phash",
    "phash_r",
    "phash_g",
    "phash_b",
    "dhash",
    "dhash_r",
    "dhash_g",
    "dhash_b",
    "hue_phash",
    "set_symbol_phash",
)
_NULL_HASHES_SQL = ", ".join(f"{col} = NULL" for col in HASH_COLUMNS)

# An unfamiliar set suddenly needing a pile of fresh ids is far more likely to
# be a roster or id-map bug than a real reprint wave, so it needs --allow-new-ids.
MAX_UNGATED_ID_ALLOCATIONS = 8

# Stored artwork this far from the roster's own scan is a different card.
ART_MISMATCH_DISTANCE = 20
# The legacy Vol. 4 repair and the roster should agree on every number; correct
# pairings measured <= 12 across the set, wrong ones ~32.
LEGACY_MAP_DISTANCE = 12

# ---------------------------------------------------------------------------
# Gem Pack volume definitions
# ---------------------------------------------------------------------------

GEM_VOLUMES: dict[str, dict] = {
    "CBB1C": {"name": "Gem Pack Vol. 1", "sealedvault_url": None},
    "CBB2C": {"name": "Gem Pack Vol. 2", "sealedvault_url": None},
    "CBB3C": {
        "name": "Gem Pack Vol. 3",
        "sealedvault_url": "https://sealedvault.com.au/pages/gem-pack-vol-3-set-information",
    },
    "CBB4C": {
        "name": "Gem Pack Vol. 4",
        "sealedvault_url": "https://sealedvault.com.au/pages/gem-pack-vol-4-set-information",
    },
    "CBB5C": {"name": "Gem Pack Vol. 5", "sealedvault_url": None},
}

# Rarity symbol mapping from SealedVault
RARITY_MAP = {
    "●": "Common",
    "◆": "Uncommon",
    "★": "Rare",
    "★★": "Gem Rare",
    "★★★": "Illustration Rare",
}

# mik's cardType, which is authoritative and already English.
MIK_SUPERTYPES = {"Pokemon": "Pokémon", "Trainer": "Trainer", "Energy": "Energy"}

# Variant pattern labels (consistent across all volumes)
VARIANT_7 = ["", "[Pokeball]", "[Stars]", "[Rotary]", "[Masterball]", "[Stamped]", ""]
VARIANT_5 = ["", "[Pokeball]", "[Stars]", "[Masterball]", "[Stamped]"]
VARIANT_4 = ["[Stamped]", "[Stamped]", "[Stamped]", "[Full Art]"]

# Extended variants for Vol 2+ (Eeveelution sets with V/VMAX/VSTAR cards)
VARIANT_14 = [
    "",
    "[Pokeball]",
    "[Stars]",
    "[Rotary]",
    "[Masterball]",
    "[Stamped]",
    "ex",
    " V",
    " V [Alt]",
    " VMAX",
    " VMAX [Alt]",
    " VSTAR",
    " [SAR]",
    " [Full Art]",
]
VARIANT_15 = [*VARIANT_14, " [IR]"]
VARIANT_11 = [
    "",
    "[Pokeball]",
    "[Stars]",
    "[Rotary]",
    "[Masterball]",
    "[Stamped]",
    "ex",
    " V",
    " VMAX",
    " VSTAR",
    " [Full Art]",
]

# Rarity pattern for 7-variant species
RARITY_7 = ["Common", "Common", "Uncommon", "Uncommon", "Rare", "Gem Rare", "Rare"]
RARITY_5 = ["Common", "Common", "Uncommon", "Rare", "Gem Rare"]
RARITY_4 = ["Gem Rare", "Gem Rare", "Gem Rare", "Illustration Rare"]
RARITY_14 = [
    "Common",
    "Common",
    "Uncommon",
    "Uncommon",
    "Rare",
    "Gem Rare",
    "Rare",
    "Rare",
    "Rare",
    "Rare",
    "Rare",
    "Rare",
    "Illustration Rare",
    "Illustration Rare",
]
RARITY_15 = [*RARITY_14, "Illustration Rare"]
RARITY_11 = [
    "Common",
    "Common",
    "Uncommon",
    "Uncommon",
    "Rare",
    "Gem Rare",
    "Rare",
    "Rare",
    "Rare",
    "Rare",
    "Illustration Rare",
]
RARITY_ENERGY_6 = [
    "Illustration Rare",
    "Illustration Rare",
    "Illustration Rare",
    "Illustration Rare",
    "Illustration Rare",
    "Illustration Rare",
]

# Species lists for volumes without SealedVault data. They supply names for
# NULL-fills only; the roster, not this list, decides which cards exist.
# Sources: PokeBeach articles, Serebii, community card lists.
_VOL1_SPECIES: list[dict] = [
    {"name": "Sprigatito", "variants": 9, "supertype": "Pokémon"},
    {"name": "Floragato", "variants": 8, "supertype": "Pokémon"},
    {"name": "Fuecoco", "variants": 9, "supertype": "Pokémon"},
    {"name": "Crocalor", "variants": 8, "supertype": "Pokémon"},
    {"name": "Quaxly", "variants": 9, "supertype": "Pokémon"},
    {"name": "Quaxwell", "variants": 8, "supertype": "Pokémon"},
    {"name": "Captain Pikachu", "variants": 9, "supertype": "Pokémon"},
    {"name": "Vulpix", "variants": 5, "supertype": "Pokémon"},
    {"name": "Pawmo", "variants": 5, "supertype": "Pokémon"},
    {"name": "Fidough", "variants": 5, "supertype": "Pokémon"},
    {"name": "Sudowoodo", "variants": 5, "supertype": "Pokémon"},
    {"name": "Rockruff", "variants": 5, "supertype": "Pokémon"},
    {"name": "Paldean Wooper", "variants": 5, "supertype": "Pokémon"},
    {"name": "Maschiff", "variants": 5, "supertype": "Pokémon"},
    {"name": "Chansey", "variants": 5, "supertype": "Pokémon"},
    {"name": "Lechonk", "variants": 5, "supertype": "Pokémon"},
    {"name": "Trainer", "variants": 4, "supertype": "Trainer"},
    {"name": "Energy", "variants": 6, "supertype": "Energy"},
]

_VOL2_SPECIES: list[dict] = [
    {"name": "Eevee", "variants": 15, "supertype": "Pokémon"},
    {"name": "Vaporeon", "variants": 14, "supertype": "Pokémon"},
    {"name": "Jolteon", "variants": 14, "supertype": "Pokémon"},
    {"name": "Flareon", "variants": 14, "supertype": "Pokémon"},
    {"name": "Espeon", "variants": 14, "supertype": "Pokémon"},
    {"name": "Umbreon", "variants": 15, "supertype": "Pokémon"},
    {"name": "Leafeon", "variants": 15, "supertype": "Pokémon"},
    {"name": "Glaceon", "variants": 14, "supertype": "Pokémon"},
    {"name": "Sylveon", "variants": 15, "supertype": "Pokémon"},
    {"name": "Trainer", "variants": 4, "supertype": "Trainer"},
    {"name": "Energy", "variants": 6, "supertype": "Energy"},
]

HARDCODED_SPECIES: dict[str, list[dict]] = {
    "CBB1C": _VOL1_SPECIES,
    "CBB2C": _VOL2_SPECIES,
}

# Names read off the Vol. 1 / Vol. 2 card faces during the tail repair, against
# pokecottage's number-keyed gallery and cross-checked on the 239 rows that
# already had images (zero phash mismatches). Keyed by printed number so the
# number, never a gallery position, carries them. The stamped twins sit ~2 bits
# from their plain counterparts in phash, so the number is their only
# discriminator — which is why these being wrong mattered.
EXPLICIT_NAMES: dict[tuple[str, str], tuple[str, str]] = {
    # Vol. 1 — six Energies had been recorded as three.
    ("CBB1C", "1801/06"): ("Grass Energy", "Grass Energy"),
    ("CBB1C", "1802/06"): ("Fire Energy", "Fire Energy"),
    ("CBB1C", "1803/06"): ("Water Energy", "Water Energy"),
    ("CBB1C", "1804/06"): ("Grass Energy [Stamped]", "Grass Energy"),
    ("CBB1C", "1805/06"): ("Fire Energy [Stamped]", "Fire Energy"),
    ("CBB1C", "1806/06"): ("Water Energy [Stamped]", "Water Energy"),
    # Vol. 2 — the whole tail arrived imageless and half-named.
    ("CBB2C", "1001/04"): ("Poke Ball", "Poke Ball"),
    ("CBB2C", "1002/04"): ("Level Ball", "Level Ball"),
    ("CBB2C", "1003/04"): ("Quick Ball", "Quick Ball"),
    ("CBB2C", "1004/04"): ("Penny", "Penny"),
    ("CBB2C", "1101/06"): ("Lightning Energy", "Lightning Energy"),
    ("CBB2C", "1102/06"): ("Psychic Energy", "Psychic Energy"),
    ("CBB2C", "1103/06"): ("Darkness Energy", "Darkness Energy"),
    ("CBB2C", "1104/06"): ("Lightning Energy [Stamped]", "Lightning Energy"),
    ("CBB2C", "1105/06"): ("Psychic Energy [Stamped]", "Psychic Energy"),
    ("CBB2C", "1106/06"): ("Darkness Energy [Stamped]", "Darkness Energy"),
}

# Rows the roster says do not exist. They are kept — 1445 session rows reference
# ch-* ids — but renamed to say what they are and stripped of their hashes so no
# scan can match them. The value is the replacement name.
RETIRED_CARD_IDS: dict[str, str] = {
    # Vol. 2's species list invented an eleven-card Pikachu sub-series
    # ("1001/11".."1011/11") that the printed 140-card set does not contain. The
    # positional zip then draped the real Trainer and Energy images over it, so
    # each of these duplicates a row in the genuine 142..151 tail. Row 133 holds
    # a repeat of 132's image, which is why eleven phantoms cover ten cards.
    "ch-CBB2C-131": "Poke Ball — retired duplicate of ch-CBB2C-142",
    "ch-CBB2C-132": "Level Ball — retired duplicate of ch-CBB2C-143",
    "ch-CBB2C-133": "Level Ball — retired duplicate of ch-CBB2C-143",
    "ch-CBB2C-134": "Quick Ball — retired duplicate of ch-CBB2C-144",
    "ch-CBB2C-135": "Penny — retired duplicate of ch-CBB2C-145",
    "ch-CBB2C-136": "Lightning Energy — retired duplicate of ch-CBB2C-146",
    "ch-CBB2C-137": "Psychic Energy — retired duplicate of ch-CBB2C-147",
    "ch-CBB2C-138": "Darkness Energy — retired duplicate of ch-CBB2C-148",
    "ch-CBB2C-139": "Lightning Energy [Stamped] — retired duplicate of ch-CBB2C-149",
    "ch-CBB2C-140": "Psychic Energy [Stamped] — retired duplicate of ch-CBB2C-150",
    "ch-CBB2C-141": "Darkness Energy [Stamped] — retired duplicate of ch-CBB2C-151",
    # Vol. 5's gallery repeats one image; this row holds the repeat, so it
    # describes no distinct card and its number is not in the roster.
    "ch-CBB5C-101": "Gem Pack Vol. 5 — retired duplicate scan (no distinct card)",
}


# ---------------------------------------------------------------------------
# Metadata sources (names only — the roster owns membership)
# ---------------------------------------------------------------------------


def scrape_sealedvault_metadata(set_id: str) -> list[dict]:
    """Scrape card names, numbers, and rarities from SealedVault.

    Returns a list of dicts with keys: number, name, name_en, rarity, supertype.
    """
    vol = GEM_VOLUMES[set_id]
    url = vol["sealedvault_url"]
    if not url:
        return []

    print(f"  Scraping metadata from {url} ...")
    resp = SESSION.get(url, timeout=30)
    resp.raise_for_status()
    html = resp.text

    rows = re.findall(
        r'<div class="sv-num">(.*?)</div>\s*<div class="sv-name">(.*?)</div>\s*<div class="sv-rarity">(.*?)</div>',
        html,
        re.DOTALL,
    )

    cards: list[dict] = []
    for num_raw, name_raw, rarity_raw in rows:
        num = num_raw.strip()
        name = name_raw.strip()
        sym_match = re.search(r'data-sym="([^"]+)"', rarity_raw)
        rarity_sym = sym_match.group(1) if sym_match else ""
        rarity = RARITY_MAP.get(rarity_sym, rarity_sym)

        # Determine supertype from name/position
        base_name = re.sub(r"\s*\[.*?\]", "", name).strip()
        base_name = re.sub(r"\s+ex$", "", base_name).strip()
        base_name = re.sub(r"\s+Full Art$", "", base_name).strip()
        species_num = int(num[:2])

        if "Energy" in name:
            supertype = "Energy"
        elif species_num >= 19 and any(
            t in name for t in ["Rod", "Ball", "Switch", "Arven", "Boss", "Professor", "Iono"]
        ):
            supertype = "Trainer"
        else:
            supertype = "Pokémon"

        cards.append(
            {
                "number": num,
                "name": name,
                "name_en": base_name,
                "rarity": rarity,
                "supertype": supertype,
            }
        )

    print(f"  Found {len(cards)} cards with metadata for {set_id}")
    return cards


def generate_metadata_from_species(set_id: str, species_list: list[dict]) -> list[dict]:
    """Generate card metadata from a hardcoded species list.

    Each species has N variants following the standard Gem Pack pattern, and the
    numbers it produces ("{species:02d}{variant:02d}/{variants:02d}") are what
    the join in attach_metadata keys on.
    """
    cards: list[dict] = []
    species_num = 1

    for species in species_list:
        name = species["name"]
        n_variants = species["variants"]
        supertype = species["supertype"]

        for v in range(1, n_variants + 1):
            num = f"{species_num:02d}{v:02d}/{n_variants:02d}"

            if supertype == "Energy":
                rarity = "Illustration Rare"
                variant_name = name
            elif supertype == "Trainer":
                rarity = "Gem Rare" if v < n_variants else "Illustration Rare"
                variant_name = name
            elif n_variants == 15:
                rarity = RARITY_15[v - 1] if v <= len(RARITY_15) else "Rare"
                suffix = VARIANT_15[v - 1] if v <= len(VARIANT_15) else ""
                if suffix.startswith(" "):
                    variant_name = f"{name}{suffix}"
                elif suffix:
                    variant_name = f"{name} {suffix}"
                else:
                    variant_name = name
            elif n_variants == 14:
                rarity = RARITY_14[v - 1] if v <= len(RARITY_14) else "Rare"
                suffix = VARIANT_14[v - 1] if v <= len(VARIANT_14) else ""
                if suffix.startswith(" "):
                    variant_name = f"{name}{suffix}"
                elif suffix:
                    variant_name = f"{name} {suffix}"
                else:
                    variant_name = name
            elif n_variants == 11:
                rarity = RARITY_11[v - 1] if v <= len(RARITY_11) else "Rare"
                suffix = VARIANT_11[v - 1] if v <= len(VARIANT_11) else ""
                if suffix.startswith(" "):
                    variant_name = f"{name}{suffix}"
                elif suffix:
                    variant_name = f"{name} {suffix}"
                else:
                    variant_name = name
            elif n_variants == 7:
                rarity = RARITY_7[v - 1] if v <= len(RARITY_7) else "Rare"
                suffix = VARIANT_7[v - 1] if v <= len(VARIANT_7) else ""
                if v == 7:
                    variant_name = f"{name} ex" if rarity == "Rare" else name
                elif suffix:
                    variant_name = f"{name} {suffix}"
                else:
                    variant_name = name
            elif n_variants == 5:
                rarity = RARITY_5[v - 1] if v <= len(RARITY_5) else "Rare"
                suffix = VARIANT_5[v - 1] if v <= len(VARIANT_5) else ""
                variant_name = f"{name} {suffix}".strip() if suffix else name
            else:
                rarity = "Common"
                variant_name = name

            base_name = re.sub(r"\s*\[.*?\]", "", variant_name).strip()
            base_name = re.sub(r"\s+(ex|V|VMAX|VSTAR)$", "", base_name).strip()

            cards.append(
                {
                    "number": num,
                    "name": variant_name,
                    "name_en": base_name,
                    "rarity": rarity,
                    "supertype": supertype,
                }
            )

        species_num += 1

    return cards


# ---------------------------------------------------------------------------
# Roster -> card records
# ---------------------------------------------------------------------------


def build_roster(set_id: str) -> list[dict]:
    """The authoritative card list for one volume, keyed by printed number."""
    roster = mik.fetch_roster(set_id)
    sizes = mik.series_sizes(roster)
    return [
        {
            "number": mik.printed_number(entry.card_index, sizes),
            "card_index": entry.card_index,
            "name_zh": entry.name_zh,
            "mik_rarity": entry.rarity,
            "supertype": MIK_SUPERTYPES.get(entry.card_type or ""),
            "image_url": mik.image_url(set_id, entry.card_index),
        }
        for entry in roster
    ]


def attach_metadata(set_id: str, roster: list[dict]) -> list[dict]:
    """Join display metadata onto the roster **by number**.

    SealedVault where it exists (Vol. 3 / Vol. 4), else the species list (Vol. 1
    / Vol. 2), overlaid with EXPLICIT_NAMES, else mik's Simplified-Chinese name
    with no English name. Vol. 5 has no English source, so it lands on the last
    of those. Everything here is only ever used to fill NULLs and to build rows
    the DB is missing — attach_metadata never decides what an existing row says.
    """
    vol = GEM_VOLUMES[set_id]
    if vol["sealedvault_url"]:
        source = scrape_sealedvault_metadata(set_id)
    elif set_id in HARDCODED_SPECIES:
        print(f"  Using hardcoded species list for {set_id}")
        source = generate_metadata_from_species(set_id, HARDCODED_SPECIES[set_id])
    else:
        source = []
    by_number = {meta["number"]: meta for meta in source}

    cards: list[dict] = []
    for entry in roster:
        meta = by_number.get(entry["number"], {})
        name = meta.get("name")
        name_en = meta.get("name_en")
        explicit = EXPLICIT_NAMES.get((set_id, entry["number"]))
        if explicit:
            name, name_en = explicit
        if not name:
            name, name_en = entry["name_zh"], None

        cards.append(
            {
                **entry,
                "name": name,
                "name_en": name_en,
                "rarity": meta.get("rarity"),
                "supertype": entry["supertype"] or meta.get("supertype"),
                "set_id": set_id,
                "set_name": vol["name"],
                "set_series": "Gem Pack",
                "language": "ch",
            }
        )
    return cards


def assign_stable_ids(
    conn: sqlite3.Connection,
    set_id: str,
    roster: list[dict],
    *,
    allow_new_ids: bool = False,
) -> list[tuple[str, str]]:
    """Attach each roster entry's DB id in place, allocating for new numbers.

    Ids are looked up in the existing number->id map and never recomputed from a
    position: session rows reference ch-* ids, so a recomputed id silently
    repoints a user's card. Numbers the DB has never seen get the next free
    sequence number, and every allocation is logged. Retired rows are excluded
    from the map because their numbers belong to the real cards they duplicate.

    Returns the (number, id) pairs it allocated.
    """
    existing: dict[str, str] = {}
    max_seq = 0
    for row in conn.execute("SELECT id, number FROM cards WHERE set_id = ? ORDER BY id", (set_id,)):
        match = re.search(r"-(\d+)$", row["id"])
        if match:
            max_seq = max(max_seq, int(match.group(1)))
        if row["id"] in RETIRED_CARD_IDS:
            continue
        existing.setdefault(row["number"], row["id"])

    allocated: list[tuple[str, str]] = []
    for entry in roster:
        card_id = existing.get(entry["number"])
        if card_id is None:
            max_seq += 1
            card_id = f"ch-{set_id}-{max_seq:03d}"
            allocated.append((entry["number"], card_id))
        entry["id"] = card_id

    for number, card_id in allocated:
        print(f"  ALLOCATE {card_id} for new number {number}")
    if len(allocated) > MAX_UNGATED_ID_ALLOCATIONS and not allow_new_ids:
        raise RuntimeError(
            f"{set_id}: {len(allocated)} new ids would be allocated — that usually means the run is "
            "against the wrong database, not that the set grew. Re-run with --allow-new-ids if it is real."
        )
    return allocated


def audit_roster_parity(conn: sqlite3.Connection, set_id: str, roster: list[dict]) -> list[str]:
    """Report every disagreement between the roster and the DB for one set.

    Three kinds: a live DB row whose number the roster does not contain (it needs
    a RETIRED_CARD_IDS entry or a repair), a roster number with no row, and two
    live rows sharing a number.
    """
    roster_numbers = {entry["number"] for entry in roster}
    problems: list[str] = []

    seen: dict[str, str] = {}
    for row in conn.execute("SELECT id, number FROM cards WHERE set_id = ? ORDER BY id", (set_id,)):
        if row["id"] in RETIRED_CARD_IDS:
            continue
        if row["number"] in seen:
            problems.append(f"{set_id}: {row['id']} and {seen[row['number']]} share number {row['number']}")
        seen[row["number"]] = row["id"]
        if row["number"] not in roster_numbers:
            problems.append(f"{set_id}: {row['id']} has number {row['number']}, which is not in the roster")

    for number in sorted(roster_numbers - set(seen)):
        problems.append(f"{set_id}: roster number {number} has no row")

    return problems


def prepare_set(
    conn: sqlite3.Connection,
    set_id: str,
    *,
    allow_new_ids: bool = False,
) -> tuple[list[dict], list[str]]:
    """Roster + metadata + stable ids for one volume, with its parity report."""
    roster = build_roster(set_id)
    print(f"  Roster: {len(roster)} cards")
    cards = attach_metadata(set_id, roster)
    assign_stable_ids(conn, set_id, cards, allow_new_ids=allow_new_ids)
    return cards, audit_roster_parity(conn, set_id, cards)


def fetch_all_gem_packs(
    conn: sqlite3.Connection,
    *,
    set_ids: list[str] | None = None,
    allow_new_ids: bool = False,
) -> list[dict]:
    """Every Gem Pack card record, ready for insert_gem_cards.

    Needs the connection because ids come from the DB. Raises on a parity
    failure: a roster/DB disagreement means the two no longer describe the same
    set, and guessing past that is exactly what this pipeline replaced. Use
    prepare_set directly to report problems without raising.
    """
    all_cards: list[dict] = []
    all_problems: list[str] = []

    for set_id in set_ids or list(GEM_VOLUMES):
        print(f"\n--- {GEM_VOLUMES[set_id]['name']} ({set_id}) ---")
        cards, problems = prepare_set(conn, set_id, allow_new_ids=allow_new_ids)
        all_cards.extend(cards)
        all_problems.extend(problems)

    if all_problems:
        raise RuntimeError("Gem Pack roster parity failed:\n  " + "\n  ".join(all_problems))
    return all_cards


# ---------------------------------------------------------------------------
# Database writes
# ---------------------------------------------------------------------------

_FILL_COLUMNS = ("name", "name_en", "rarity", "supertype", "image_url_small", "image_url_large")

_UPSERT_SQL = """
INSERT INTO cards (
    id, name, number, set_id, set_name, set_series,
    rarity, supertype, subtypes, types,
    national_pokedex_numbers, legalities, rules,
    attacks_json, weaknesses_json, resistances_json,
    image_url_small, image_url_large, set_ptcgo_code, language, name_en
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '[]', '[]', '[]', '{}', '[]', '[]', '[]', '[]', ?, ?, '', ?, ?)
ON CONFLICT(id) DO UPDATE SET
    name = COALESCE(cards.name, excluded.name),
    name_en = COALESCE(cards.name_en, excluded.name_en),
    rarity = COALESCE(cards.rarity, excluded.rarity),
    supertype = COALESCE(cards.supertype, excluded.supertype),
    image_url_small = COALESCE(cards.image_url_small, excluded.image_url_small),
    image_url_large = COALESCE(cards.image_url_large, excluded.image_url_large)
"""


def clear_derived_art(conn: sqlite3.Connection, card_id: str, images_dir: Path, *, dry_run: bool = False) -> None:
    """Drop everything derived from a row's artwork: hash columns and cached PNG.

    Every write that changes image_url_large must call this in the same
    transaction. Skipping the hashes leaves the row matching artwork it no
    longer shows; skipping the file leaves the stale art on disk, where
    download_gem_images will skip re-fetching it and energy_symbol.py will read
    it.
    """
    print(f"    clearing hashes + cached PNG for {card_id}")
    if dry_run:
        return
    conn.execute(f"UPDATE cards SET {_NULL_HASHES_SQL} WHERE id = ?", (card_id,))
    (images_dir / f"{card_id.replace('/', '_')}.png").unlink(missing_ok=True)


def repoint_image(
    conn: sqlite3.Connection,
    card_id: str,
    url: str,
    images_dir: Path,
    *,
    dry_run: bool = False,
) -> bool:
    """Point one row at a different image, dropping everything derived from the old one.

    The generic replacement for the per-set image realignment scripts. Returns
    True when the URL actually moved; an unchanged URL touches neither the
    hashes nor the cached file.
    """
    row = conn.execute("SELECT image_url_large FROM cards WHERE id = ?", (card_id,)).fetchone()
    if row is None:
        print(f"  MISSING ROW {card_id}")
        return False
    if row["image_url_large"] == url:
        return False

    print(f"  {card_id}: {row['image_url_large']} -> {url}")
    clear_derived_art(conn, card_id, images_dir, dry_run=dry_run)
    if not dry_run:
        conn.execute("UPDATE cards SET image_url_small = ?, image_url_large = ? WHERE id = ?", (url, url, card_id))
    return True


def repoint_to_roster(
    conn: sqlite3.Connection,
    card_ids: list[str],
    images_dir: Path,
    *,
    dry_run: bool = False,
) -> int:
    """Repoint the named rows at the roster's image for the number they carry."""
    changed = 0
    for card_id in card_ids:
        row = conn.execute("SELECT set_id, number FROM cards WHERE id = ?", (card_id,)).fetchone()
        if row is None:
            print(f"  MISSING ROW {card_id}")
            continue
        by_number = {entry["number"]: entry for entry in build_roster(row["set_id"])}
        entry = by_number.get(row["number"])
        if entry is None:
            print(f"  {card_id}: number {row['number']} is not in the {row['set_id']} roster")
            continue
        if repoint_image(conn, card_id, entry["image_url"], images_dir, dry_run=dry_run):
            changed += 1
    if not dry_run:
        conn.commit()
    return changed


def insert_gem_cards(
    conn: sqlite3.Connection,
    cards: list[dict],
    images_dir: Path = IMAGES_DIR,
    *,
    dry_run: bool = False,
) -> dict[str, int]:
    """Create the rows the roster has and the DB lacks; fill NULLs on the rest.

    Fill-only by design (see the module docstring): name, name_en, rarity,
    supertype and the image URLs are written only where the row has none, so
    every hand repair survives every rerun. number, set_id and language are
    asserted rather than rewritten — a disagreement means the id map is wrong,
    which is reported, not papered over.
    """
    stats = {"created": 0, "filled": 0, "unchanged": 0, "conflicts": 0}

    for card in cards:
        row = conn.execute(
            "SELECT id, number, set_id, language, name, name_en, rarity, supertype, "
            "image_url_small, image_url_large FROM cards WHERE id = ?",
            (card["id"],),
        ).fetchone()

        values = {
            "name": card["name"],
            "name_en": card["name_en"],
            "rarity": card["rarity"],
            "supertype": card["supertype"],
            "image_url_small": card["image_url"],
            "image_url_large": card["image_url"],
        }

        if row is not None:
            conflicts = [
                f"{col}: {row[col]!r} != {card[col]!r}"
                for col in ("number", "set_id", "language")
                if row[col] != card[col]
            ]
            if conflicts:
                print(f"  CONFLICT {card['id']}: {'; '.join(conflicts)}")
                stats["conflicts"] += 1
                continue

            fills = {col: values[col] for col in _FILL_COLUMNS if row[col] is None and values[col] is not None}
            if not fills:
                stats["unchanged"] += 1
                continue
            print(f"  FILL {card['id']} ({card['number']}): {', '.join(sorted(fills))}")
            # Fill-only can only move image_url_large off NULL, but a row that
            # somehow carries hashes without a URL must not keep them.
            if "image_url_large" in fills and row["image_url_large"] is not None:
                clear_derived_art(conn, card["id"], images_dir, dry_run=dry_run)
            stats["filled"] += 1
        else:
            print(f"  CREATE {card['id']} ({card['number']}) {card['name']}")
            stats["created"] += 1

        if not dry_run:
            conn.execute(
                _UPSERT_SQL,
                (
                    card["id"],
                    card["name"],
                    card["number"],
                    card["set_id"],
                    card["set_name"],
                    card["set_series"],
                    card["rarity"],
                    card["supertype"],
                    card["image_url"],
                    card["image_url"],
                    card["language"],
                    card["name_en"],
                ),
            )

    if not dry_run:
        conn.commit()
    print(
        f"  created {stats['created']}, filled {stats['filled']}, "
        f"unchanged {stats['unchanged']}, conflicts {stats['conflicts']}"
    )
    return stats


def retire_rows(conn: sqlite3.Connection, *, dry_run: bool = False) -> int:
    """Rename every RETIRED_CARD_IDS row truthfully and clear its hashes.

    Retired rows are kept, never deleted — sessions reference their ids — and
    keep their number and image so what the row used to claim stays legible.
    Clearing the hashes is what takes them out of the match index.
    """
    changed = 0
    for card_id, name in RETIRED_CARD_IDS.items():
        row = conn.execute("SELECT name, phash FROM cards WHERE id = ?", (card_id,)).fetchone()
        if row is None:
            print(f"  MISSING ROW {card_id}")
            continue
        if row["name"] == name and row["phash"] is None:
            continue
        print(f"  RETIRE {card_id}: {row['name']!r} -> {name!r}")
        if not dry_run:
            conn.execute(
                f"UPDATE cards SET name = ?, name_en = ?, {_NULL_HASHES_SQL} WHERE id = ?",
                (name, name, card_id),
            )
        changed += 1
    if not dry_run:
        conn.commit()
    return changed


# ---------------------------------------------------------------------------
# Image downloading
# ---------------------------------------------------------------------------


def download_image(card_id: str, url: str, images_dir: Path) -> tuple[str, bool]:
    """Download a single card image."""
    if not url:
        return card_id, False
    filepath = images_dir / f"{card_id.replace('/', '_')}.png"
    if filepath.exists() and filepath.stat().st_size > 0:
        return card_id, True
    try:
        resp = SESSION.get(url, timeout=30)
        resp.raise_for_status()
        filepath.write_bytes(resp.content)
        return card_id, True
    except Exception:
        return card_id, False


def download_gem_images(conn: sqlite3.Connection, images_dir: Path, workers: int = 8):
    """Download all Gem Pack card images that haven't been downloaded yet."""
    images_dir.mkdir(parents=True, exist_ok=True)

    rows = conn.execute(
        "SELECT id, image_url_large FROM cards WHERE language='ch' AND image_url_large IS NOT NULL"
    ).fetchall()

    to_download = []
    for row in rows:
        filepath = images_dir / f"{row['id'].replace('/', '_')}.png"
        if not filepath.exists() or filepath.stat().st_size == 0:
            to_download.append((row["id"], row["image_url_large"]))

    if not to_download:
        print(f"  All {len(rows)} Chinese card images already downloaded.")
        return

    print(f"  Downloading {len(to_download)} images ({len(rows) - len(to_download)} already cached)...")
    success = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(download_image, cid, url, images_dir): cid for cid, url in to_download}
        for i, future in enumerate(as_completed(futures)):
            _, ok = future.result()
            if ok:
                success += 1
            if (i + 1) % 50 == 0:
                print(f"  Progress: {i + 1}/{len(to_download)} (success: {success})")

    print(f"  Downloaded {success}/{len(to_download)} images.")


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def _artwork_phash(url: str) -> str:
    resp = SESSION.get(url, timeout=30)
    resp.raise_for_status()
    return compute_artwork_phash(Image.open(BytesIO(resp.content)).convert("RGB"))[0]


def _distance(left: str, right: str) -> int:
    return imagehash.hex_to_hash(left) - imagehash.hex_to_hash(right)


def _check_row(set_id: str, by_number: dict[str, dict], row: sqlite3.Row) -> list[str]:
    """Checks 2 and 3 of ``verify`` for one row: hash/URL and number/art coherence."""
    found: list[str] = []
    try:
        stored_art = _artwork_phash(row["image_url_large"])
    except Exception as exc:
        return [f"{set_id}: {row['id']} stored image unreadable: {exc}"]

    if row["phash"] and stored_art != row["phash"]:
        found.append(
            f"{set_id}: {row['id']} ({row['number']}) stored phash {row['phash']} != "
            f"{stored_art} recomputed from its own image (d={_distance(stored_art, row['phash'])})"
        )

    entry = by_number.get(row["number"])
    if entry is None:
        return found
    try:
        roster_art = _artwork_phash(entry["image_url"])
    except Exception as exc:
        found.append(f"{set_id}: roster image for {row['number']} unreadable: {exc}")
        return found

    distance = _distance(stored_art, roster_art)
    if distance > ART_MISMATCH_DISTANCE:
        found.append(
            f"{set_id}: {row['id']} ({row['number']}) {row['name']!r} shows different art "
            f"than the roster's {row['number']} (d={distance})"
        )
    return found


def verify(conn: sqlite3.Connection, set_ids: list[str], workers: int = 8) -> list[str]:
    """Cross-check the stored rows against the roster and against the pixels.

    Four checks, in the order they catch things:

    1. Roster parity — membership and numbers still agree.
    2. Hash/URL coherence — the stored phash really is the hash of the artwork
       at the stored URL. This is the detector for a repoint that forgot to
       rehash, the failure mode that made the Vol. 4 repair non-durable.
    3. Number/art coherence — the stored artwork and the roster's own scan of
       that number are the same picture. Whole-card phash cannot do this (the
       frame dominates: Pikachu scored within 8 bits of a Poke Ball), which is
       why every hash here is the artwork crop.
    4. Retired rows have no hashes, and live rows all do.
    """
    problems: list[str] = []

    for set_id in set_ids:
        print(f"\n--- verifying {set_id} ---")
        roster = build_roster(set_id)
        by_number = {entry["number"]: entry for entry in roster}
        problems += audit_roster_parity(conn, set_id, roster)

        rows = conn.execute(
            "SELECT id, number, name, phash, image_url_large FROM cards WHERE set_id = ? ORDER BY id",
            (set_id,),
        ).fetchall()

        live = []
        for row in rows:
            if row["id"] in RETIRED_CARD_IDS:
                if row["phash"] is not None:
                    problems.append(f"{set_id}: retired {row['id']} still has a phash")
                continue
            if row["phash"] is None:
                problems.append(f"{set_id}: {row['id']} ({row['number']}) has no phash")
            if row["image_url_large"]:
                live.append(row)
            else:
                problems.append(f"{set_id}: {row['id']} ({row['number']}) has no image URL")

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_check_row, set_id, by_number, row) for row in live]
            for future in as_completed(futures):
                problems += future.result()

        print(f"  checked {len(live)} images")

    return problems


def verify_legacy_map(workers: int = 8) -> list[str]:
    """Replay the Vol. 4 hand repair against the roster, once, as history.

    scripts/assets/cbb4c_image_fix_map.json is the number->image mapping read off
    all 191 Vol. 4 card faces before a number-keyed source was found. Every
    number the two agree on is independent confirmation of both; after this
    passes the asset is inert.
    """
    num2url: dict[str, str] = json.loads(LEGACY_CBB4C_MAP.read_text())
    by_number = {entry["number"]: entry for entry in build_roster("CBB4C")}
    print(f"[legacy map] {len(num2url)} number->url entries")

    def _compare(number: str, legacy_url: str) -> str | None:
        entry = by_number.get(number)
        if entry is None:
            return f"legacy map number {number} is not in the CBB4C roster"
        try:
            distance = _distance(_artwork_phash(legacy_url), _artwork_phash(entry["image_url"]))
        except Exception as exc:
            return f"legacy map {number}: image unreadable: {exc}"
        if distance > LEGACY_MAP_DISTANCE:
            return f"legacy map {number}: hand-read art differs from the roster's (d={distance})"
        return None

    problems: list[str] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_compare, number, url) for number, url in num2url.items()]
        for future in as_completed(futures):
            problem = future.result()
            if problem:
                problems.append(problem)
    print(f"[legacy map] {len(num2url) - len(problems)}/{len(num2url)} numbers agree with the roster")
    return problems


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed the Chinese Gem Pack sets from the mik.moe roster")
    parser.add_argument("--sets", help=f"comma-separated subset of {','.join(GEM_VOLUMES)}")
    parser.add_argument("--dry-run", action="store_true", help="report what would change, write nothing")
    parser.add_argument("--repoint", nargs="+", metavar="CARD_ID", help="repoint these rows at the roster's image")
    parser.add_argument("--verify", action="store_true", help="cross-check stored rows against roster and pixels")
    parser.add_argument("--verify-legacy-map", action="store_true", help="replay the Vol. 4 hand repair")
    parser.add_argument("--allow-new-ids", action="store_true", help="permit a large batch of id allocations")
    parser.add_argument("--skip-images", action="store_true", help="skip downloading card images")
    parser.add_argument("--workers", type=int, default=8, help="download/verification thread count")
    args = parser.parse_args()

    set_ids = [s.strip() for s in args.sets.split(",")] if args.sets else list(GEM_VOLUMES)
    unknown = [s for s in set_ids if s not in GEM_VOLUMES]
    if unknown:
        parser.error(f"unknown set(s): {', '.join(unknown)}")

    if args.dry_run:
        print("=== DRY RUN (no writes) ===")

    conn = get_connection()
    try:
        if args.repoint:
            changed = repoint_to_roster(conn, args.repoint, IMAGES_DIR, dry_run=args.dry_run)
            print(f"\n{'would repoint' if args.dry_run else 'repointed'} {changed} rows")
            return 0

        if args.verify or args.verify_legacy_map:
            problems = verify(conn, set_ids, workers=args.workers) if args.verify else []
            if args.verify_legacy_map:
                problems += verify_legacy_map(workers=args.workers)
            for problem in problems:
                print(f"  PROBLEM {problem}")
            print(f"\n=== {len(problems)} problems ===")
            return 1 if problems else 0

        print("=== Chinese Gem Pack Seeder ===")
        all_cards: list[dict] = []
        all_problems: list[str] = []
        for set_id in set_ids:
            print(f"\n--- {GEM_VOLUMES[set_id]['name']} ({set_id}) ---")
            cards, problems = prepare_set(conn, set_id, allow_new_ids=args.allow_new_ids)
            all_cards += cards
            all_problems += problems
            insert_gem_cards(conn, cards, IMAGES_DIR, dry_run=args.dry_run)

        print("\n--- retirements ---")
        retired = retire_rows(conn, dry_run=args.dry_run)
        print(f"  {'would retire' if args.dry_run else 'retired'} {retired} rows")

        if all_problems:
            print("\n--- roster parity ---")
            for problem in all_problems:
                print(f"  PROBLEM {problem}")

        if not args.skip_images and not args.dry_run:
            print("\nDownloading card images...")
            download_gem_images(conn, IMAGES_DIR, workers=args.workers)

        ch_count = conn.execute("SELECT COUNT(*) AS cnt FROM cards WHERE language='ch'").fetchone()["cnt"]
        print(f"\n=== Complete: {len(all_cards)} roster cards, {ch_count} Chinese rows in database ===")
        return 1 if all_problems else 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
