#!/usr/bin/env python3
"""
Download all English Pokemon TCG card data from the PokemonTCG/pokemon-tcg-data
GitHub repository, download card images, compute perceptual hashes, and store
everything in SQLite.

Data is fetched from GitHub raw files (not the pokemontcg.io API) to avoid
Cloudflare/firewall issues on restricted networks.

Usage:
    python scripts/build_card_db.py [--skip-images] [--skip-hashes] [--workers N]
"""

import argparse
import json
import re
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path

import imagehash
import requests
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import contextlib

from app.db.database import DB_PATH, get_connection, init_db

# refactor-shim: these helpers moved to scripts/cardbuild/ and are re-exported
# here so existing importers (rebuild_catchall_sets.py,
# fix_reprint_image_url_collisions.py) keep working unchanged.
from scripts.cardbuild.image_hash import (
    IMAGES_DIR,
    SESSION,
    compute_artwork_dhash,
    compute_artwork_hue_phash,
    compute_artwork_phash,
    download_image,
)
from scripts.cardbuild.limitless import limitless_get as _limitless_get
from scripts.cardbuild.normalize import _clean_product_name, _normalize_card_number
from scripts.cardbuild.set_metadata import PRODUCTID_KEYED_SET_IDS, TCGCSV_SUPPLEMENTAL_SETS

GITHUB_RAW = "https://raw.githubusercontent.com/PokemonTCG/pokemon-tcg-data/master"
TCGDEX_API = "https://api.tcgdex.net/v2/ja"
TCGDEX_EN_API = "https://api.tcgdex.net/v2/en"
TCGDEX_CH_API = "https://api.tcgdex.net/v2/zh-tw"


# Trainer Kit sets where both half-decks share a single TCGCSV group and use
# identical 1/30..30/30 numbering.  We split each group into two sets (a/b)
# by assigning the first 30 unique card numbers to deck A and the remaining to
# deck B, mirroring how tk1a/tk1b are structured.
TCGCSV_SPLIT_TRAINER_KITS: list[dict] = [
    {
        "group_id": 1536,
        "deck_a": {"set_id": "xytka", "set_name": "XY Trainer Kit Latias", "abbreviation": "XYTKA", "series": "XY"},
        "deck_b": {"set_id": "xytkb", "set_name": "XY Trainer Kit Latios", "abbreviation": "XYTKB", "series": "XY"},
    },
    {
        "group_id": 1538,
        "deck_a": {
            "set_id": "bwtke",
            "set_name": "BW Trainer Kit: Excadrill",
            "abbreviation": "BWTKE",
            "series": "Black & White",
        },
        "deck_b": {
            "set_id": "bwtkz",
            "set_name": "BW Trainer Kit: Zoroark",
            "abbreviation": "BWTKZ",
            "series": "Black & White",
        },
    },
]

# Legacy gap-fill list — kept for reference; the universal gap-fill step below
# now auto-detects ALL sets that need gap-filling using SET_ID_TO_GROUP_ID.
TCGCSV_GAP_FILL_SETS = [
    # SVP: GitHub source only goes to ~165, TCGCSV has 280+
    {
        "group_id": 22872,
        "set_id": "svp",
        "set_name": "Scarlet & Violet Black Star Promos",
        "abbreviation": "SVP",
        "series": "Scarlet & Violet",
    },
]


def fetch_sets() -> list[dict]:
    """Fetch the list of all English sets from the GitHub repo."""
    print("  Fetching set list from GitHub...")
    resp = SESSION.get(f"{GITHUB_RAW}/sets/en.json", timeout=30)
    resp.raise_for_status()
    sets = resp.json()
    print(f"  Found {len(sets)} sets.")
    return sets


def fetch_cards_for_set(set_id: str) -> list[dict]:
    """Fetch all cards for one set from the GitHub repo."""
    resp = SESSION.get(f"{GITHUB_RAW}/cards/en/{set_id}.json", timeout=30)
    resp.raise_for_status()
    return resp.json()


def fetch_all_cards_from_github(sets: list[dict]) -> list[dict]:
    """Fetch all English cards set-by-set from the GitHub repository."""
    all_cards = []

    for i, s in enumerate(sets):
        set_id = s["id"]
        set_name = s.get("name", set_id)
        try:
            cards = fetch_cards_for_set(set_id)
            # Embed the set info into each card (GitHub data doesn't nest it)
            for card in cards:
                card["set"] = s
            all_cards.extend(cards)
            print(f"  [{i + 1}/{len(sets)}] {set_name}: {len(cards)} cards (total: {len(all_cards)})")
        except requests.exceptions.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                print(f"  [{i + 1}/{len(sets)}] {set_name}: not found on GitHub, skipping")
            else:
                print(f"  [{i + 1}/{len(sets)}] {set_name}: error {e}, skipping")
        except Exception as e:
            print(f"  [{i + 1}/{len(sets)}] {set_name}: error {e}, skipping")

        time.sleep(0.05)

    return all_cards


def insert_cards(conn: sqlite3.Connection, cards: list[dict]):
    """Insert card metadata into the database."""
    print(f"Inserting {len(cards)} cards into database...")
    for card in cards:
        tcgplayer = card.get("tcgplayer") or {}
        prices = tcgplayer.get("prices") or {}
        images = card.get("images") or {}
        card_set = card.get("set") or {}

        best_price = None
        for variant in ["holofoil", "normal", "reverseHolofoil", "1stEditionHolofoil", "1stEditionNormal"]:
            if variant in prices and prices[variant].get("market"):
                best_price = prices[variant]
                break
        if best_price is None:
            for variant in prices:
                if isinstance(prices[variant], dict) and prices[variant].get("market"):
                    best_price = prices[variant]
                    break

        conn.execute(
            """INSERT INTO cards (
                id, name, number, set_id, set_name, set_series,
                set_printed_total, set_total, set_release_date,
                rarity, supertype, subtypes,
                hp, types, artist, flavor_text, evolves_from,
                image_url_small, image_url_large,
                tcgplayer_url, tcgplayer_price_market, tcgplayer_price_low,
                tcgplayer_price_mid, tcgplayer_price_high,
                tcgplayer_prices_json, national_pokedex_numbers,
                legalities, rules, attacks_json, weaknesses_json,
                resistances_json, retreat_cost, set_ptcgo_code, variant
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name, number=excluded.number,
                set_id=excluded.set_id, set_name=excluded.set_name,
                set_series=excluded.set_series, set_printed_total=excluded.set_printed_total,
                set_total=excluded.set_total, set_release_date=excluded.set_release_date,
                rarity=excluded.rarity,
                supertype=excluded.supertype, subtypes=excluded.subtypes,
                hp=excluded.hp, types=excluded.types,
                artist=excluded.artist, flavor_text=excluded.flavor_text,
                evolves_from=excluded.evolves_from,
                image_url_small=excluded.image_url_small,
                image_url_large=excluded.image_url_large,
                tcgplayer_url=excluded.tcgplayer_url,
                tcgplayer_price_market=excluded.tcgplayer_price_market,
                tcgplayer_price_low=excluded.tcgplayer_price_low,
                tcgplayer_price_mid=excluded.tcgplayer_price_mid,
                tcgplayer_price_high=excluded.tcgplayer_price_high,
                tcgplayer_prices_json=excluded.tcgplayer_prices_json,
                national_pokedex_numbers=excluded.national_pokedex_numbers,
                legalities=excluded.legalities, rules=excluded.rules,
                attacks_json=excluded.attacks_json, weaknesses_json=excluded.weaknesses_json,
                resistances_json=excluded.resistances_json, retreat_cost=excluded.retreat_cost,
                set_ptcgo_code=excluded.set_ptcgo_code,
                variant=excluded.variant
            """,
            (
                card["id"],
                card["name"],
                card.get("number", ""),
                card_set.get("id", ""),
                card_set.get("name", ""),
                card_set.get("series", ""),
                card_set.get("printedTotal"),
                card_set.get("total"),
                card_set.get("releaseDate"),
                card.get("rarity"),
                card.get("supertype"),
                json.dumps(card.get("subtypes") or []),
                card.get("hp"),
                json.dumps(card.get("types") or []),
                card.get("artist"),
                card.get("flavorText"),
                card.get("evolvesFrom"),
                images.get("small"),
                images.get("large"),
                tcgplayer.get("url"),
                best_price["market"] if best_price else None,
                best_price.get("low") if best_price else None,
                best_price.get("mid") if best_price else None,
                best_price.get("high") if best_price else None,
                json.dumps(prices) if prices else None,
                json.dumps(card.get("nationalPokedexNumbers") or []),
                json.dumps(card.get("legalities") or {}),
                json.dumps(card.get("rules") or []),
                json.dumps(card.get("attacks") or []),
                json.dumps(card.get("weaknesses") or []),
                json.dumps(card.get("resistances") or []),
                card.get("convertedRetreatCost"),
                card_set.get("ptcgoCode", ""),
                card.get("variant"),
            ),
        )
    conn.commit()
    print(f"  Inserted {len(cards)} cards.")


# ---------------------------------------------------------------------------
# TCGCSV supplemental English sets
# ---------------------------------------------------------------------------


def _tcgcsv_card_type_to_supertype(card_type: str) -> str:
    """Map a TCGCSV extendedData 'Card Type' value to a Pokemon TCG supertype."""
    ct = card_type.lower()
    if "energy" in ct:
        return "Energy"
    if ct.startswith("trainer"):
        return "Trainer"
    return "Pokémon"


def _is_stamped_product(product_name: str) -> bool:
    """Check if a TCGCSV product name indicates a stamped/staff variant.

    Covers "(Stamped)", set-branded stamps like "(Pitch Black Stamped)"
    (including the "(Patch Black Stamp)" typo TCGCSV ships), and "[Staff]"
    promos — all of which share a card number with their base printing.
    """
    return bool(re.search(r"\([^)]*\bStamp(?:ed)?\b[^)]*\)|\[Staff\]", product_name, re.IGNORECASE))


def _build_tcgcsv_card(product: dict, set_info: dict, number: str, variant: str | None = None) -> dict:
    """Build a card dict from a TCGCSV product, compatible with insert_cards()."""
    set_id = set_info["set_id"]
    # Sanitize "/" in number for URL-safe card IDs (e.g. "098/193" -> "098_193")
    safe_number = number.replace("/", "_")
    card_id = f"{set_id}-{safe_number}" if not variant else f"{set_id}-{safe_number}-{variant}"
    name = _clean_product_name(product.get("name", ""), number)
    ext_data = {e["name"]: e.get("value", "") for e in product.get("extendedData", [])}
    card_type = ext_data.get("Card Type", "")
    rarity = ext_data.get("Rarity")
    image_url_small = product.get("imageUrl", "")
    image_url_large = image_url_small.replace("_200w.jpg", "_400w.jpg") if image_url_small else ""

    return {
        "id": card_id,
        "name": name,
        "number": number,
        "variant": variant,
        "supertype": _tcgcsv_card_type_to_supertype(card_type),
        "rarity": rarity,
        "set": {
            "id": set_id,
            "name": set_info["set_name"],
            "series": set_info["series"],
            "printedTotal": None,
            "total": None,
            "releaseDate": set_info.get("release_date"),
            "ptcgoCode": set_info["abbreviation"],
        },
        "images": {
            "small": image_url_small,
            "large": image_url_large,
        },
        "tcgplayer": {
            "url": product.get("url", ""),
            "prices": {},
        },
        "subtypes": [],
        "hp": None,
        "types": [],
        "artist": None,
        "flavorText": None,
        "evolvesFrom": None,
        "nationalPokedexNumbers": [],
        "legalities": {},
        "rules": [],
        "attacks": [],
        "weaknesses": [],
        "resistances": [],
        "convertedRetreatCost": None,
    }


def _extract_cards_from_products(
    products: list[dict],
    set_info: dict,
    skip_numbers: set[str] | None = None,
) -> list[dict]:
    """Extract card dicts from TCGCSV products, handling stamped variants.

    If *skip_numbers* is provided, base cards with those numbers are skipped
    (but stamped variants of those numbers are still imported).

    For catch-all sets like MCAP, different cards can share the same normalized
    number (e.g. Ceruledge 098/193 vs Galarian Slowking 098/198).  A two-pass
    approach detects these collisions and preserves the full raw number
    (including /total) so each unique card gets its own DB entry.
    """
    # --- Pass 1: detect number collisions between genuinely different cards ---
    from collections import defaultdict

    number_to_names: dict[str, set[str]] = defaultdict(set)
    product_infos: list[tuple[dict, str, str]] = []  # (product, raw_number, norm_number)

    for product in products:
        ext_data = {e["name"]: e.get("value", "") for e in product.get("extendedData", [])}
        raw_number = ext_data.get("Number")
        if not raw_number:
            continue
        norm = _normalize_card_number(raw_number)
        clean_name = _clean_product_name(product.get("name", ""), norm)
        number_to_names[norm].add(clean_name)
        product_infos.append((product, raw_number.strip(), norm))

    collision_numbers = {n for n, names in number_to_names.items() if len(names) > 1}

    # --- Pass 2: build card list with proper dedup ---
    seen_keys: set[str] = set()  # dedup keys: "123" for base, "123-stamped" for stamped
    cards: list[dict] = []

    for product, raw_number, norm_number in product_infos:
        product_name = product.get("name", "")

        # For colliding numbers, use the full raw number to disambiguate
        if norm_number in collision_numbers:
            number = raw_number  # e.g. "098/193"
        else:
            number = norm_number  # e.g. "98"

        stamped = _is_stamped_product(product_name)
        variant = "stamped" if stamped else None
        dedup_key = f"{number}-stamped" if stamped else number

        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        # For gap-fill: skip base cards already in DB (but allow stamped variants)
        if skip_numbers and not stamped and norm_number in skip_numbers:
            continue

        cards.append(_build_tcgcsv_card(product, set_info, number, variant))

    return cards


def fetch_tcgcsv_supplemental_cards(conn: sqlite3.Connection) -> list[dict]:
    """Fetch English cards from TCGCSV for sets missing from the GitHub source.

    Returns a list of card dicts in the same format as fetch_all_cards_from_github()
    so they can be passed directly to insert_cards().
    """
    from app.services.tcgcsv_api import fetch_group_products

    # Find which supplemental sets are already in the DB
    existing_set_ids = {
        row["set_id"] for row in conn.execute("SELECT DISTINCT set_id FROM cards WHERE language = 'en'").fetchall()
    }

    all_cards: list[dict] = []
    for set_info in TCGCSV_SUPPLEMENTAL_SETS:
        set_id = set_info["set_id"]
        if set_id in existing_set_ids:
            print(f"    {set_info['set_name']}: already in DB, skipping")
            continue

        # Belt + braces: never re-seed number-keyed rows into a set that has
        # already been re-keyed by productId — that creates shadow duplicates
        # (the ble/mcap/ppsc stale-row incident).
        if set_id in PRODUCTID_KEYED_SET_IDS:
            has_pkeyed = conn.execute(
                "SELECT 1 FROM cards WHERE set_id = ? AND id LIKE ? LIMIT 1",
                (set_id, f"{set_id}-p%"),
            ).fetchone()
            if has_pkeyed:
                print(
                    f"    {set_info['set_name']}: productId-keyed rows exist, skipping (see rebuild_catchall_sets.py)"
                )
                continue

        print(f"    Fetching {set_info['set_name']} (group {set_info['group_id']})...")
        try:
            products = fetch_group_products(set_info["group_id"])
        except Exception as e:
            print(f"    Error fetching {set_info['set_name']}: {e}")
            continue

        set_cards = _extract_cards_from_products(products, set_info)
        all_cards.extend(set_cards)
        print(f"    {set_info['set_name']}: {len(set_cards)} cards")

    return all_cards


def fetch_tcgcsv_split_trainer_kits(conn: sqlite3.Connection) -> list[dict]:
    """Import trainer-kit groups that pack two half-decks into one TCGCSV group.

    Each half-deck uses the same 1/30..30/30 numbering, so we split by
    tracking which card numbers we've already seen: the first occurrence of
    each number goes to deck A, the second to deck B.
    """
    from app.services.tcgcsv_api import fetch_group_products

    existing_set_ids = {
        row["set_id"] for row in conn.execute("SELECT DISTINCT set_id FROM cards WHERE language = 'en'").fetchall()
    }

    all_cards: list[dict] = []
    for kit in TCGCSV_SPLIT_TRAINER_KITS:
        deck_a = kit["deck_a"]
        deck_b = kit["deck_b"]

        if deck_a["set_id"] in existing_set_ids and deck_b["set_id"] in existing_set_ids:
            print(f"    {deck_a['set_name']} + {deck_b['set_name']}: already in DB, skipping")
            continue

        print(f"    Fetching group {kit['group_id']} ({deck_a['set_name']} / {deck_b['set_name']})...")
        try:
            products = fetch_group_products(kit["group_id"])
        except Exception as e:
            print(f"    Error: {e}")
            continue

        # Assign products to deck A or B: first occurrence of each card number
        # goes to A, second occurrence to B.
        seen_numbers: set[str] = set()
        products_a: list[dict] = []
        products_b: list[dict] = []

        for product in products:
            ext_data = {e["name"]: e.get("value", "") for e in product.get("extendedData", [])}
            raw_number = ext_data.get("Number", "")
            if not raw_number:
                continue
            norm = _normalize_card_number(raw_number)
            if norm not in seen_numbers:
                seen_numbers.add(norm)
                products_a.append(product)
            else:
                products_b.append(product)

        if deck_a["set_id"] not in existing_set_ids:
            cards_a = _extract_cards_from_products(products_a, deck_a)
            all_cards.extend(cards_a)
            print(f"      {deck_a['set_name']}: {len(cards_a)} cards")

        if deck_b["set_id"] not in existing_set_ids:
            cards_b = _extract_cards_from_products(products_b, deck_b)
            all_cards.extend(cards_b)
            print(f"      {deck_b['set_name']}: {len(cards_b)} cards")

    return all_cards


def fetch_tcgcsv_gap_fill_cards(conn: sqlite3.Connection) -> list[dict]:
    """Fetch missing cards from TCGCSV for sets already in the DB but incomplete.

    Only imports cards whose numbers don't already exist, preserving the richer
    GitHub metadata for existing cards. Stamped variants are always imported
    as separate entries (e.g. 'svp-30-stamped').
    """
    from app.services.tcgcsv_api import fetch_group_products

    all_cards: list[dict] = []
    for set_info in TCGCSV_GAP_FILL_SETS:
        set_id = set_info["set_id"]

        # Get existing card numbers and IDs for this set
        # Int-normalize: some sets store zero-padded numbers (e.g. mep-074) that
        # must still match TCGCSV's normalized "74", else we'd re-add duplicates.
        existing_numbers = {
            _normalize_card_number(row["number"])
            for row in conn.execute(
                "SELECT number FROM cards WHERE set_id = ? AND language = 'en'",
                (set_id,),
            ).fetchall()
        }
        existing_ids = {
            row["id"]
            for row in conn.execute(
                "SELECT id FROM cards WHERE set_id = ? AND language = 'en'",
                (set_id,),
            ).fetchall()
        }

        print(f"    Fetching {set_info['set_name']} (group {set_info['group_id']})...")
        print(f"      Existing: {len(existing_numbers)} card numbers in DB")
        try:
            products = fetch_group_products(set_info["group_id"])
        except Exception as e:
            print(f"    Error fetching {set_info['set_name']}: {e}")
            continue

        set_cards = _extract_cards_from_products(
            products,
            set_info,
            skip_numbers=existing_numbers,
        )
        # Also skip stamped variants already in DB (from a previous run)
        set_cards = [c for c in set_cards if c["id"] not in existing_ids]
        all_cards.extend(set_cards)
        print(f"      Gap-filled: {len(set_cards)} new cards")

    return all_cards


def fetch_tcgcsv_universal_gap_fill(conn: sqlite3.Connection, only_set_ids: set[str] | None = None) -> list[dict]:
    """Auto-detect and gap-fill ALL English sets from TCGCSV.

    Pass *only_set_ids* to restrict the sweep to specific sets (used by
    scripts/pull_new_sets.py for fast targeted refreshes).

    Iterates through every English set in the DB, looks up its TCGCSV group ID,
    and imports any cards that exist on TCGCSV but are missing from the DB.
    This catches gaps in both GitHub-sourced sets and TCGCSV supplemental sets.

    Cards whose numbers already exist in the DB are skipped, preserving richer
    metadata from the primary source (GitHub or initial TCGCSV import).
    """
    from app.services.tcgcsv_api import SET_ID_TO_GROUP_ID, fetch_group_products, find_group_id

    # Get all English sets from DB with their metadata
    db_sets = conn.execute("""
        SELECT set_id, set_name, set_ptcgo_code, set_series,
               COUNT(*) as card_count
        FROM cards
        WHERE language = 'en'
        GROUP BY set_id
        ORDER BY set_id
    """).fetchall()

    all_cards: list[dict] = []
    sets_checked = 0
    sets_skipped = 0

    for row in db_sets:
        set_id = row["set_id"]
        set_name = row["set_name"]

        if only_set_ids is not None and set_id not in only_set_ids:
            sets_skipped += 1
            continue

        # productId-keyed catch-all sets are owned by rebuild_catchall_sets.py;
        # number-based gap-fill would re-seed them with shadow duplicates.
        if set_id in PRODUCTID_KEYED_SET_IDS:
            sets_skipped += 1
            continue

        # Look up TCGCSV group ID
        group_id = SET_ID_TO_GROUP_ID.get(set_id)
        if not group_id:
            group_id = find_group_id(set_id, set_name)
        if not group_id:
            sets_skipped += 1
            continue

        sets_checked += 1

        # Get existing card numbers and IDs for this set
        # Int-normalize to match TCGCSV numbers against zero-padded DB rows (mep-074 vs "74")
        existing_numbers = {
            _normalize_card_number(r["number"])
            for r in conn.execute(
                "SELECT number FROM cards WHERE set_id = ? AND language = 'en'",
                (set_id,),
            ).fetchall()
        }
        existing_ids = {
            r["id"]
            for r in conn.execute(
                "SELECT id FROM cards WHERE set_id = ? AND language = 'en'",
                (set_id,),
            ).fetchall()
        }

        try:
            products = fetch_group_products(group_id)
        except Exception as e:
            print(f"    {set_name}: error fetching from TCGCSV: {e}")
            continue

        set_info = {
            "set_id": set_id,
            "set_name": set_name,
            "abbreviation": row["set_ptcgo_code"] or set_id.upper(),
            "series": row["set_series"] or "Other",
            "group_id": group_id,
        }

        new_cards = _extract_cards_from_products(
            products,
            set_info,
            skip_numbers=existing_numbers,
        )
        # Also skip entries already in DB (e.g. stamped variants from a previous run)
        new_cards = [c for c in new_cards if c["id"] not in existing_ids]

        if new_cards:
            all_cards.extend(new_cards)
            print(f"    {set_name}: +{len(new_cards)} new cards")

    print(f"  Checked {sets_checked} sets ({sets_skipped} skipped — no TCGCSV group found)")
    return all_cards


# ---------------------------------------------------------------------------
# Energy reprint import — sets with bonus energy cards sharing Pokemon numbers
# ---------------------------------------------------------------------------

# Sets where TCGCSV energy reprints have numbers colliding with existing Pokemon.
# These are stored under SVE with new sequential numbers.
_ENERGY_REPRINT_SETS: dict[str, int] = {
    "sv6pt5": 23529,  # Shrouded Fable: reverse holo energies numbered 1-8
}

_ENERGY_TYPE_ORDER = [
    "Grass",
    "Fire",
    "Water",
    "Lightning",
    "Psychic",
    "Fighting",
    "Darkness",
    "Metal",
]


def fetch_energy_reprint_cards(conn: sqlite3.Connection) -> list[dict]:
    """Import bonus energy cards from sets where they collide with Pokemon numbers.

    These reverse holo energy reprints are stored under the SVE set with
    numbers continuing after 24 (SVE's native 1-24 range).
    """
    from app.services.tcgcsv_api import fetch_group_products, product_id_from_url

    existing_rows = conn.execute(
        "SELECT id, tcgplayer_url FROM cards WHERE set_id = 'sve' AND language = 'en'"
    ).fetchall()
    existing_sve = {r["id"] for r in existing_rows}
    # Dedup by TCGPlayer productId, not number-derived id: a re-run assigns the
    # next free number to an already-imported product, so an id-only guard would
    # re-create it as a phantom duplicate (see dedup_sve_energies.py).
    existing_pids = {pid for r in existing_rows if (pid := product_id_from_url(r["tcgplayer_url"]))}

    sve_meta = conn.execute(
        "SELECT set_name, set_series, set_ptcgo_code FROM cards WHERE set_id = 'sve' LIMIT 1"
    ).fetchone()
    if not sve_meta:
        print("  SVE set not found in DB, skipping energy reprint import.")
        return []

    next_number = (
        max(
            (
                int(r["number"])
                for r in conn.execute("SELECT number FROM cards WHERE set_id = 'sve' AND language = 'en'").fetchall()
                if r["number"].isdigit()
            ),
            default=24,
        )
        + 1
    )

    all_cards: list[dict] = []

    for source_set_id, group_id in _ENERGY_REPRINT_SETS.items():
        existing_non_energy = {
            r["number"]
            for r in conn.execute(
                "SELECT number FROM cards WHERE set_id = ? AND language = 'en' AND name NOT LIKE '%Energy%'",
                (source_set_id,),
            ).fetchall()
        }

        try:
            products = fetch_group_products(group_id)
        except Exception as e:
            print(f"  {source_set_id}: error fetching from TCGCSV: {e}")
            continue

        energy_products = []
        for p in products:
            ext = {e["name"]: e.get("value", "") for e in p.get("extendedData", [])}
            raw_num = ext.get("Number", "")
            if not raw_num:
                continue
            norm = _normalize_card_number(raw_num)
            name = _clean_product_name(p.get("name", ""), norm)
            ct = ext.get("Card Type", "").lower()
            if "energy" not in ct or "Basic" not in name:
                continue
            if norm not in existing_non_energy:
                continue
            energy_products.append((p, name, norm))

        if not energy_products:
            continue

        def _energy_sort_key(item):
            _, name, _ = item
            lower = name.lower()
            for i, t in enumerate(_ENERGY_TYPE_ORDER):
                if t.lower() in lower:
                    return i
            return 99

        energy_products.sort(key=_energy_sort_key)

        set_info = {
            "set_id": "sve",
            "set_name": sve_meta["set_name"],
            "abbreviation": sve_meta["set_ptcgo_code"] or "SVE",
            "series": sve_meta["set_series"] or "Scarlet & Violet",
        }

        for product, name, _ in energy_products:
            pid = str(product.get("productId", "")) or None
            if pid and pid in existing_pids:
                continue
            card = _build_tcgcsv_card(product, set_info, str(next_number))
            card["name"] = name
            if card["id"] in existing_sve:
                continue
            all_cards.append(card)
            if pid:
                existing_pids.add(pid)
            print(f"    sve-{next_number}: {name} (from {source_set_id})")
            next_number += 1

    return all_cards


# ---------------------------------------------------------------------------
# Limitless TCG – Japanese card scraper
# ---------------------------------------------------------------------------

LIMITLESS_BASE = "https://limitlesstcg.com"
LIMITLESS_CDN = "https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com/tpc"


def fetch_limitless_ja_sets() -> list[dict]:
    """Scrape Limitless for all Japanese set IDs and names."""
    import re

    print("  Fetching Japanese set list from Limitless TCG...")
    resp = _limitless_get(f"{LIMITLESS_BASE}/cards/jp")

    set_ids = sorted(set(re.findall(r"/cards/jp/([A-Za-z0-9]+)(?:/|\"|\')", resp.text)))
    sets = []
    for sid in set_ids:
        sets.append({"id": sid})
    print(f"  Found {len(sets)} Japanese sets on Limitless.")
    return sets


def fetch_limitless_set_detail(set_id: str) -> dict:
    """Scrape a Limitless set page for set name and card number list."""
    import re

    resp = _limitless_get(f"{LIMITLESS_BASE}/cards/jp/{set_id}")

    # Extract English set name from title: "Pokémon GO (S10b) – Limitless"
    title_match = re.search(r"<title>(.*?)\s*–\s*Limitless", resp.text)
    set_name_en = ""
    if title_match:
        raw_title = title_match.group(1).strip()
        # Remove the set code suffix like "(S10b)"
        set_name_en = re.sub(r"\s*\([A-Za-z0-9]+\)\s*$", "", raw_title).strip()

    # Get card numbers (numeric) and non-numeric IDs (e.g. "LIG" for basic energies)
    all_ids = set(re.findall(rf"/cards/jp/{re.escape(set_id)}/([A-Za-z0-9]+)", resp.text))
    numeric_ids = sorted([x for x in all_ids if x.isdigit()], key=int)
    non_numeric_ids = sorted(x for x in all_ids if not x.isdigit())
    # Combine: numbered cards first, then non-numeric (energy abbreviations, etc.)
    card_nums = numeric_ids + non_numeric_ids

    return {
        "set_id": set_id,
        "set_name_en": set_name_en,
        "card_nums": card_nums,
        "printed_total": int(numeric_ids[-1]) if numeric_ids else 0,
    }


def fetch_all_limitless_ja_cards() -> tuple[list[dict], dict[str, str]]:
    """Fetch all Japanese cards from Limitless TCG.

    Fetches set pages (1 request per set, ~257 total) to get card numbers
    and English set names, then builds card stubs with CDN image URLs.
    Card metadata (name, HP, etc.) is NOT fetched per-card — English names
    are backfilled later via cross-reference with the English card database.

    Returns (cards, set_names_en) where set_names_en maps set_id -> English name.
    """
    sets = fetch_limitless_ja_sets()
    all_cards: list[dict] = []
    set_names_en: dict[str, str] = {}

    for i, s in enumerate(sets):
        set_id = s["id"]
        try:
            detail = fetch_limitless_set_detail(set_id)
        except Exception as e:
            print(f"  [{i + 1}/{len(sets)}] {set_id}: error: {e}")
            continue

        card_nums = detail["card_nums"]
        set_name_en = detail["set_name_en"]
        set_names_en[set_id] = set_name_en

        for num in card_nums:
            all_cards.append(
                {
                    "id": f"ja-{set_id}-{num}",
                    "name": "",
                    "number": num,
                    "set_id": set_id,
                    "set_name": set_name_en or set_id,
                    "set_printed_total": detail["printed_total"],
                    "language": "ja",
                    "image_url_large": f"{LIMITLESS_CDN}/{set_id}/{set_id}_{num}_R_JP_LG.png",
                    "image_url_small": f"{LIMITLESS_CDN}/{set_id}/{set_id}_{num}_R_JP_SM.png",
                }
            )

        if (i + 1) % 25 == 0 or (i + 1) == len(sets):
            print(f"  [{i + 1}/{len(sets)}] sets scanned, {len(all_cards)} cards so far")
        time.sleep(0.05)

    print(f"  Done: {len(all_cards)} cards across {len(set_names_en)} sets.")
    return all_cards, set_names_en


def insert_cards_limitless(conn: sqlite3.Connection, cards: list[dict]):
    """Insert Japanese cards scraped from Limitless into the database."""
    print(f"Inserting {len(cards)} Limitless Japanese cards into database...")
    for card in cards:
        conn.execute(
            """INSERT INTO cards (
                id, name, number, set_id, set_name, set_series,
                set_printed_total, set_total, set_release_date,
                rarity, supertype, subtypes,
                hp, types, artist, flavor_text, evolves_from,
                image_url_small, image_url_large,
                tcgplayer_url, tcgplayer_price_market, tcgplayer_price_low,
                tcgplayer_price_mid, tcgplayer_price_high,
                tcgplayer_prices_json, national_pokedex_numbers,
                legalities, rules, attacks_json, weaknesses_json,
                resistances_json, retreat_cost, set_ptcgo_code,
                language, set_symbol_url, name_en
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name=COALESCE(NULLIF(excluded.name, ''), cards.name),
                number=excluded.number,
                set_id=excluded.set_id,
                set_name=COALESCE(NULLIF(excluded.set_name, ''), cards.set_name),
                set_printed_total=COALESCE(excluded.set_printed_total, cards.set_printed_total),
                rarity=COALESCE(excluded.rarity, cards.rarity),
                supertype=COALESCE(excluded.supertype, cards.supertype),
                subtypes=CASE WHEN excluded.subtypes IS NOT NULL AND excluded.subtypes != '[]'
                              THEN excluded.subtypes ELSE cards.subtypes END,
                hp=COALESCE(excluded.hp, cards.hp),
                types=CASE WHEN excluded.types IS NOT NULL AND excluded.types != '[]'
                           THEN excluded.types ELSE cards.types END,
                artist=COALESCE(excluded.artist, cards.artist),
                image_url_small=COALESCE(excluded.image_url_small, cards.image_url_small),
                image_url_large=COALESCE(excluded.image_url_large, cards.image_url_large),
                attacks_json=CASE WHEN excluded.attacks_json IS NOT NULL AND excluded.attacks_json != '[]'
                                  THEN excluded.attacks_json ELSE cards.attacks_json END,
                weaknesses_json=CASE WHEN excluded.weaknesses_json IS NOT NULL AND excluded.weaknesses_json != '[]'
                                     THEN excluded.weaknesses_json ELSE cards.weaknesses_json END,
                resistances_json=CASE WHEN excluded.resistances_json IS NOT NULL AND excluded.resistances_json != '[]'
                                      THEN excluded.resistances_json ELSE cards.resistances_json END,
                retreat_cost=COALESCE(excluded.retreat_cost, cards.retreat_cost),
                language=excluded.language,
                name_en=COALESCE(excluded.name_en, cards.name_en)
            """,
            (
                card["id"],
                card.get("name", ""),
                card["number"],
                card["set_id"],
                card.get("set_name", card["set_id"]),
                None,  # set_series
                card.get("set_printed_total"),
                None,  # set_total
                None,  # set_release_date
                card.get("rarity"),
                card.get("supertype"),
                json.dumps(card.get("subtypes") or []),
                card.get("hp"),
                json.dumps(card.get("types") or []),
                card.get("artist"),
                None,  # flavor_text
                card.get("evolves_from"),
                card.get("image_url_small"),
                card.get("image_url_large"),
                None,  # tcgplayer_url
                None,  # tcgplayer_price_market
                None,  # tcgplayer_price_low
                None,  # tcgplayer_price_mid
                None,  # tcgplayer_price_high
                None,  # tcgplayer_prices_json
                None,  # national_pokedex_numbers
                None,  # legalities
                None,  # rules
                json.dumps(card.get("attacks") or []),
                json.dumps(card.get("weaknesses") or []),
                json.dumps(card.get("resistances") or []),
                card.get("retreat_cost"),
                "",  # set_ptcgo_code
                "ja",
                None,  # set_symbol_url
                None,  # name_en (populated later via cross-reference)
            ),
        )
    conn.commit()
    print(f"  Inserted {len(cards)} Japanese cards.")


def backfill_name_en(conn: sqlite3.Connection, language: str = "ja"):
    """Populate name_en for non-English cards by cross-referencing English cards.

    Matches by card number within equivalent sets. Falls back to Pokedex number
    matching for cards without a direct match.
    """
    label = {"ja": "Japanese", "ch": "Chinese"}.get(language, language)
    print(f"Backfilling English names for {label} cards...")

    # Strategy 1: Match by number within same set_id
    cur = conn.execute(
        """
        UPDATE cards SET name_en = (
            SELECT e.name FROM cards e
            WHERE e.language = 'en' AND e.number = cards.number
            AND LOWER(e.set_id) = LOWER(cards.set_id)
            LIMIT 1
        ) WHERE language = ? AND name_en IS NULL
    """,
        (language,),
    )
    direct = cur.rowcount
    conn.commit()

    # Strategy 2: For Pokemon cards, match by Pokedex number + card number pattern
    cur = conn.execute(
        """
        UPDATE cards SET name_en = (
            SELECT e.name FROM cards e
            WHERE e.language = 'en'
            AND e.national_pokedex_numbers = cards.national_pokedex_numbers
            AND e.national_pokedex_numbers IS NOT NULL
            AND e.national_pokedex_numbers != '[]'
            AND e.number = cards.number
            LIMIT 1
        ) WHERE language = ? AND name_en IS NULL
        AND national_pokedex_numbers IS NOT NULL
        AND national_pokedex_numbers != '[]'
    """,
        (language,),
    )
    pokedex = cur.rowcount
    conn.commit()

    remaining = conn.execute(
        "SELECT COUNT(*) as cnt FROM cards WHERE language=? AND name_en IS NULL", (language,)
    ).fetchone()["cnt"]
    total = conn.execute("SELECT COUNT(*) as cnt FROM cards WHERE language=?", (language,)).fetchone()["cnt"]

    print(f"  Direct set match: {direct}")
    print(f"  Pokedex match: {pokedex}")
    print(f"  Remaining without English name: {remaining}/{total}")


def deduplicate_ja_cards(conn: sqlite3.Connection):
    """Remove duplicate Japanese cards that exist from both TCGdex and Limitless.

    TCGdex uses zero-padded numbers (ja-SV4M-003) while Limitless uses unpadded
    (ja-SV4M-3). When both exist for the same set+number, keep the one with
    richer metadata (non-empty name, typically TCGdex) and merge image URLs
    from the other (typically Limitless) so we don't lose images.
    """
    print("Deduplicating Japanese cards...")

    # Find groups of JA cards with same set_id and equivalent numeric card number
    rows = conn.execute(
        "SELECT id, set_id, number, name, image_url_large, image_url_small FROM cards WHERE language = 'ja'"
    ).fetchall()

    # Group by (set_id, normalized_number)
    from collections import defaultdict

    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in rows:
        num = row["number"]
        try:
            normalized = str(int(num))
        except (ValueError, TypeError):
            normalized = num
        groups[(row["set_id"], normalized)].append(dict(row))

    delete_ids = []
    merged = 0
    for (_set_id, _num), cards in groups.items():
        if len(cards) < 2:
            continue

        # Prefer cards with non-empty names (TCGdex has full metadata)
        named = [c for c in cards if c["name"]]
        unnamed = [c for c in cards if not c["name"]]

        if named and unnamed:
            keep = named[0]
            donor = unnamed[0]
            # Copy image URLs from Limitless to TCGdex if TCGdex is missing them
            if not keep["image_url_large"] and donor["image_url_large"]:
                conn.execute(
                    "UPDATE cards SET image_url_large = ?, image_url_small = ? WHERE id = ?",
                    (donor["image_url_large"], donor["image_url_small"], keep["id"]),
                )
                merged += 1
            delete_ids.extend(c["id"] for c in unnamed)
        elif len(cards) > 1:
            # All same quality — keep the one with zero-padded number (TCGdex convention)
            cards_sorted = sorted(cards, key=lambda c: len(c["number"]), reverse=True)
            delete_ids.extend(c["id"] for c in cards_sorted[1:])

    if delete_ids:
        # Delete in batches
        for i in range(0, len(delete_ids), 500):
            batch = delete_ids[i : i + 500]
            placeholders = ",".join("?" for _ in batch)
            conn.execute(f"DELETE FROM cards WHERE id IN ({placeholders})", batch)
        conn.commit()

    print(f"  Removed {len(delete_ids)} duplicate Japanese cards.")
    if merged:
        print(f"  Merged image URLs from Limitless into {merged} TCGdex cards.")


def backfill_ja_limitless_images(conn: sqlite3.Connection):
    """Construct Limitless CDN image URLs for JA cards missing images.

    After dedup, some JA cards (from TCGdex) may still lack image URLs.
    This constructs the standard Limitless CDN URL pattern and validates
    per-set with a HEAD request before applying.
    """
    rows = conn.execute(
        "SELECT id, set_id, number FROM cards "
        "WHERE language = 'ja' AND (image_url_large IS NULL OR image_url_large = '')"
    ).fetchall()

    if not rows:
        print("  No JA cards missing images.")
        return

    from collections import defaultdict

    by_set: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_set[r["set_id"]].append(dict(r))

    print(f"  {len(rows)} JA cards missing images across {len(by_set)} sets.")

    updated = 0
    skipped_sets = 0
    for set_id, cards in sorted(by_set.items()):
        test_url = f"{LIMITLESS_CDN}/{set_id}/{set_id}_1_R_JP_LG.png"
        try:
            resp = SESSION.head(test_url, timeout=10)
            if resp.status_code >= 400:
                skipped_sets += 1
                continue
        except Exception:
            skipped_sets += 1
            continue

        for card in cards:
            num = card["number"]
            try:
                unpadded = str(int(num))
            except (ValueError, TypeError):
                unpadded = num
            url_lg = f"{LIMITLESS_CDN}/{set_id}/{set_id}_{unpadded}_R_JP_LG.png"
            url_sm = f"{LIMITLESS_CDN}/{set_id}/{set_id}_{unpadded}_R_JP_SM.png"
            conn.execute(
                "UPDATE cards SET image_url_large = ?, image_url_small = ? WHERE id = ?",
                (url_lg, url_sm, card["id"]),
            )
            updated += 1

    conn.commit()
    print(f"  Backfilled {updated} image URLs ({skipped_sets} sets skipped — no CDN coverage).")


def reconcile_ja_image_filenames(conn: sqlite3.Connection, images_dir: Path):
    """Rename orphaned image files to match surviving card IDs after dedup.

    After dedup keeps zero-padded TCGdex IDs (ja-SV11B-009) and deletes
    Limitless IDs (ja-SV11B-9), downloaded image files still use the old
    Limitless names. This renames them to match.
    """
    import re as _re

    db_ids = {r["id"] for r in conn.execute("SELECT id FROM cards WHERE language = 'ja'").fetchall()}

    renamed = 0
    for f in images_dir.iterdir():
        if not f.name.startswith("ja-") or not f.name.endswith(".png"):
            continue
        card_id = f.stem
        if card_id in db_ids:
            continue

        m = _re.match(r"^(ja-[A-Za-z0-9]+-?)(\d+)$", card_id)
        if not m:
            continue
        prefix, num_str = m.group(1), m.group(2)
        padded = num_str.zfill(3)
        if padded == num_str:
            continue
        new_id = f"{prefix}{padded}"
        if new_id in db_ids:
            dst = images_dir / f"{new_id}.png"
            if not dst.exists():
                f.rename(dst)
                renamed += 1

    print(f"  Renamed {renamed} orphaned image files to match TCGdex card IDs.")


# ---------------------------------------------------------------------------
# TCGCSV metadata backfill for Japanese cards
# ---------------------------------------------------------------------------

_ENERGY_COST_RE = re.compile(r"\[([^\]]+)\]")
_ATTACK_DAMAGE_RE = re.compile(r"\((\d+\+?)\)\s*$")
_ATTACK_DAMAGE_BARE_RE = re.compile(r"\s+(\d+\+?)\s*$")


def _parse_tcgcsv_attack(text: str) -> dict:
    """Parse a TCGCSV attack string into our attack dict format.

    Input:  '[Fighting][Colorless] Over Slice (80+)<br> You may discard ...'
    Output: {"cost": ["Fighting", "Colorless"], "name": "Over Slice",
             "damage": "80+", "effect": "You may discard ..."}
    """
    # Extract energy costs: [Fighting][Colorless]
    costs = _ENERGY_COST_RE.findall(text)
    remaining = _ENERGY_COST_RE.sub("", text).strip()

    # Split on <br> to separate name+damage from effect
    parts = re.split(r"<br>\s*", remaining, maxsplit=1)
    name_damage = parts[0].strip()
    effect = parts[1].strip() if len(parts) > 1 else None
    # Clean any leftover HTML tags from effect
    if effect:
        effect = re.sub(r"<[^>]+>", "", effect).strip()

    # Extract damage from parentheses: "Over Slice (80+)" → name, damage
    m = _ATTACK_DAMAGE_RE.search(name_damage)
    if m:
        damage = m.group(1)
        name = name_damage[: m.start()].strip()
    else:
        # Try bare damage at end: "Take Down 20"
        m = _ATTACK_DAMAGE_BARE_RE.search(name_damage)
        if m:
            damage = m.group(1)
            name = name_damage[: m.start()].strip()
        else:
            damage = None
            name = name_damage

    attack: dict = {"cost": costs, "name": name}
    if damage:
        attack["damage"] = damage
    if effect:
        attack["effect"] = effect
    return attack


def _parse_tcgcsv_weakness(text: str) -> list[dict]:
    """Parse 'Grass x2' → [{"type": "Grass", "value": "×2"}]."""
    if not text:
        return []
    m = re.match(r"(\w+)\s+(x\d+|[+-]\d+)", text, re.IGNORECASE)
    if m:
        wtype = m.group(1)
        value = m.group(2).replace("x", "×")
        return [{"type": wtype, "value": value}]
    return []


def _stage_to_supertype(stage: str | None) -> str | None:
    """Map TCGCSV Stage value to supertype."""
    if not stage:
        return None
    sl = stage.lower()
    if sl in (
        "basic",
        "stage 1",
        "stage 2",
        "mega",
        "restored",
        "baby",
        "legend",
        "break",
        "v",
        "vmax",
        "vstar",
        "gx",
        "ex",
        "level up",
        "v-union",
    ):
        return "Pokémon"
    if sl in (
        "trainer",
        "item",
        "supporter",
        "stadium",
        "tool",
        "technical machine",
        "special",
        "rocket's secret machine",
    ):
        return "Trainer"
    if "energy" in sl:
        return "Energy"
    return "Pokémon"  # default for unknown stages with HP


def backfill_ja_metadata_tcgcsv(conn: sqlite3.Connection, only_set_ids: set[str] | None = None):
    """Backfill missing metadata for Japanese cards using TCGCSV (TCGPlayer).

    TCGCSV category 85 (Pokemon Japan) provides English names, HP, types,
    attacks, weakness, retreat cost, rarity, and stage for Japanese cards.
    This fills the massive gap left by Limitless-only card stubs that have
    no metadata beyond images and card numbers. *only_set_ids* scopes it to
    freshly imported sets (pull_new_sets.py --ja-sets).
    """
    from app.services.tcgcsv_api import (
        POKEMON_JP_CATEGORY_ID,
        fetch_all_jp_groups,
        fetch_group_products,
    )

    # Find JA sets that have cards needing metadata
    rows = conn.execute("""
        SELECT set_id, set_name, COUNT(*) as cnt
        FROM cards
        WHERE language = 'ja' AND (name = '' OR name IS NULL)
        GROUP BY set_id
        ORDER BY cnt DESC
    """).fetchall()

    if not rows:
        print("  No Japanese cards need metadata backfill.")
        return

    sets_needing = {r["set_id"]: r for r in rows if only_set_ids is None or r["set_id"] in only_set_ids}
    total_needing = sum(r["cnt"] for r in sets_needing.values())
    print(f"  {total_needing} cards across {len(sets_needing)} sets need metadata.")

    # Fetch all JP groups from TCGCSV and build lookup maps
    groups = fetch_all_jp_groups()
    abbr_map: dict[str, dict] = {}  # abbreviation (lower) → group
    norm_abbr_map: dict[str, dict] = {}  # abbreviation minus hyphens (SV-P → svp) → group
    name_map: dict[str, dict] = {}  # name part (lower) → group
    for g in groups:
        abbr = (g.get("abbreviation") or "").lower()
        if abbr:
            abbr_map.setdefault(abbr, g)
            norm_abbr_map.setdefault(re.sub(r"[^a-z0-9]", "", abbr), g)
        gname = g.get("name", "").lower().strip()
        if ": " in gname:
            part = gname.split(": ")[-1]
        else:
            part = gname
        if part:
            name_map.setdefault(part, g)

    total_updated = 0
    sets_matched = 0
    sets_unmatched = 0

    for set_id, row_info in sets_needing.items():
        set_name = row_info["set_name"]

        # Try to find the TCGCSV group for this JA set
        sid_lower = set_id.lower()
        group = abbr_map.get(sid_lower)
        if not group:
            # Try zero-padded
            padded = re.sub(r"([a-z])(\d)$", r"\g<1>0\2", sid_lower)
            if padded != sid_lower:
                group = abbr_map.get(padded)
        if not group:
            # Hyphen-insensitive: TCGCSV promo abbreviations are SV-P/SM-P/...,
            # our set_ids are SVP/SMP/...
            group = norm_abbr_map.get(re.sub(r"[^a-z0-9]", "", sid_lower))
        if not group and set_name:
            # Try name match
            import difflib

            sn = set_name.lower().strip()
            group = name_map.get(sn)
            if not group:
                close = difflib.get_close_matches(sn, list(name_map.keys()), n=1, cutoff=0.82)
                if close:
                    group = name_map[close[0]]

        if not group:
            sets_unmatched += 1
            continue

        group_id = group["groupId"]
        group_name = group.get("name", "")

        try:
            products = fetch_group_products(group_id, category_id=POKEMON_JP_CATEGORY_ID)
        except Exception as e:
            print(f"    Error fetching {set_id} ({group_name}): {e}")
            continue

        if not products:
            continue

        # Build product lookup by normalized card number
        products_by_number: dict[str, dict] = {}
        for prod in products:
            ext = {e["name"]: e.get("value", "") for e in prod.get("extendedData", [])}
            raw_num = ext.get("Number", "")
            if not raw_num:
                continue
            norm = raw_num.split("/")[0].strip()
            if norm.isdigit():
                norm = str(int(norm))
            products_by_number.setdefault(norm, (prod, ext))

        # Get all cards needing metadata in this set
        cards = conn.execute(
            """SELECT id, number FROM cards
               WHERE language = 'ja' AND set_id = ? AND (name = '' OR name IS NULL)""",
            (set_id,),
        ).fetchall()

        set_updated = 0
        for card in cards:
            card_num = card["number"]
            # Normalize our DB number too
            norm_num = card_num
            if norm_num.isdigit():
                norm_num = str(int(norm_num))

            match = products_by_number.get(norm_num)
            if not match:
                continue

            prod, ext = match
            en_name = _clean_product_name(prod.get("name", ""), card_num)
            hp = ext.get("HP") or None
            card_type = ext.get("CardType", ext.get("Card Type", ""))
            stage = ext.get("Stage", "")
            rarity = ext.get("Rarity") or None
            weakness_raw = ext.get("Weakness", "")
            retreat_raw = ext.get("Retreat Cost", "")
            description = ext.get("Description", "")

            # Parse types
            types: list[str] = []
            if card_type and "energy" not in card_type.lower() and "trainer" not in card_type.lower():
                types = [card_type]

            # Parse subtypes from stage
            subtypes: list[str] = [stage] if stage else []

            # Determine supertype
            supertype = _stage_to_supertype(stage)
            if not supertype and hp:
                supertype = "Pokémon"
            if not supertype:
                supertype = _tcgcsv_card_type_to_supertype(card_type)

            # Parse attacks
            attacks: list[dict] = []
            for i in range(1, 5):
                atk_text = ext.get(f"Attack {i}", "")
                if atk_text:
                    attacks.append(_parse_tcgcsv_attack(atk_text))

            # Parse weakness
            weaknesses = _parse_tcgcsv_weakness(weakness_raw)

            # Parse retreat cost (TCGCSV omits it when 0)
            retreat_cost = None
            if retreat_raw and retreat_raw.isdigit():
                retreat_cost = int(retreat_raw)
            elif hp:
                retreat_cost = 0

            # Parse ability/rules from description
            rules: list[str] = []
            if description:
                clean_desc = re.sub(r"<[^>]+>", "", description).strip()
                if clean_desc:
                    rules = [clean_desc]

            # TCGPlayer URL
            tcgplayer_url = prod.get("url", "") or None

            conn.execute(
                """UPDATE cards SET
                    name_en = COALESCE(name_en, ?),
                    hp = COALESCE(hp, ?),
                    types = CASE WHEN types IS NULL OR types = '[]' THEN ? ELSE types END,
                    supertype = COALESCE(supertype, ?),
                    subtypes = CASE WHEN subtypes IS NULL OR subtypes = '[]' THEN ? ELSE subtypes END,
                    rarity = COALESCE(rarity, ?),
                    attacks_json = CASE WHEN attacks_json IS NULL OR attacks_json = '[]' THEN ? ELSE attacks_json END,
                    weaknesses_json = CASE WHEN weaknesses_json IS NULL OR weaknesses_json = '[]' THEN ? ELSE weaknesses_json END,
                    retreat_cost = COALESCE(retreat_cost, ?),
                    rules = CASE WHEN rules IS NULL OR rules = '[]' THEN ? ELSE rules END,
                    tcgplayer_url = COALESCE(tcgplayer_url, ?)
                WHERE id = ?""",
                (
                    en_name or None,
                    hp,
                    json.dumps(types),
                    supertype,
                    json.dumps(subtypes),
                    rarity,
                    json.dumps(attacks),
                    json.dumps(weaknesses),
                    retreat_cost,
                    json.dumps(rules),
                    tcgplayer_url,
                    card["id"],
                ),
            )
            set_updated += 1

        if set_updated:
            conn.commit()
            total_updated += set_updated
            sets_matched += 1
            print(f"    {set_id:15s} ({group_name}): {set_updated}/{row_info['cnt']} cards updated")

    print(f"\n  TCGCSV backfill complete: {total_updated} cards updated across {sets_matched} sets.")
    if sets_unmatched:
        print(f"  {sets_unmatched} sets could not be matched to a TCGCSV group.")


def _single_pokedex(raw: str | None) -> int | None:
    """Return the lone national Pokedex number from a JSON-encoded list, else None.

    Returns None for empty/missing values (Trainers, Energy) and for multi-Pokemon
    cards, where a single-species identity check would be ambiguous.
    """
    if not raw:
        return None
    try:
        nums = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(nums, list) and len(nums) == 1 and isinstance(nums[0], int):
        return nums[0]
    return None


def backfill_name_en_phash(conn: sqlite3.Connection, language: str = "ja"):
    """Populate name_en for non-English cards by matching phash to English cards.

    For each card of the given language that still has no name_en, find the closest
    English card by perceptual hash using a BK-tree for efficient nearest-neighbor
    search. If the distance is within a tight threshold, copy the English card's name.
    """
    from app.services.identification.bktree import BKTree
    from app.services.identification.hashing import hex_to_int

    # Max hamming distance for a confident match. Cards that carry a Pokedex number can use the
    # looser threshold because we additionally require the Pokedex number to agree (see below).
    # Cards without a Pokedex number (Trainers, Energy) have no such cross-check, so they use a
    # tighter threshold -- a loose fuzzy match there previously mislabeled e.g. Water Energy as
    # "Scraggy".
    MATCH_THRESHOLD = 12
    NO_POKEDEX_THRESHOLD = 8
    label = {"ja": "Japanese", "ch": "Chinese"}.get(language, language)

    # Load all EN card hashes (plus Pokedex numbers for the agreement guard)
    en_rows = conn.execute(
        "SELECT id, name, phash, national_pokedex_numbers FROM cards "
        "WHERE language='en' AND phash IS NOT NULL AND name IS NOT NULL AND name != ''"
    ).fetchall()
    if not en_rows:
        print("  No English cards with hashes found, skipping phash backfill.")
        return

    print(f"  Building English BK-tree index ({len(en_rows)} cards)...")
    bk_tree = BKTree()
    en_names: dict[str, str] = {}
    en_pokedex: dict[str, int | None] = {}
    for row in en_rows:
        try:
            bk_tree.insert(row["id"], hex_to_int(row["phash"]))
            en_names[row["id"]] = row["name"]
            en_pokedex[row["id"]] = _single_pokedex(row["national_pokedex_numbers"])
        except Exception:
            continue

    # Load cards of the target language that need name_en
    ja_rows = conn.execute(
        "SELECT id, phash, national_pokedex_numbers FROM cards "
        "WHERE language=? AND phash IS NOT NULL AND (name_en IS NULL OR name_en = '')",
        (language,),
    ).fetchall()
    print(f"  Matching {len(ja_rows)} {label} cards against English index...")

    matched = 0
    for i, ja_row in enumerate(ja_rows):
        try:
            ja_hash = hex_to_int(ja_row["phash"])
        except Exception:
            continue

        ja_pdex = _single_pokedex(ja_row["national_pokedex_numbers"])
        results = bk_tree.search(ja_hash, MATCH_THRESHOLD)
        # Prefer the closest candidate; when this card has a Pokedex number, only accept a
        # candidate whose Pokedex number agrees, so a fuzzy match can never assign a different
        # species. When this card has no Pokedex number, require a tighter distance.
        chosen_id = None
        for cand_id, cand_dist in sorted(results, key=lambda x: x[1]):
            if ja_pdex is not None:
                if en_pokedex.get(cand_id) == ja_pdex:
                    chosen_id = cand_id
                    break
            elif cand_dist <= NO_POKEDEX_THRESHOLD:
                chosen_id = cand_id
                break

        if chosen_id:
            best_name = en_names.get(chosen_id)
            if best_name:
                conn.execute(
                    "UPDATE cards SET name_en = ? WHERE id = ?",
                    (best_name, ja_row["id"]),
                )
                matched += 1

        if (i + 1) % 5000 == 0:
            conn.commit()
            print(f"  Progress: {i + 1}/{len(ja_rows)} (matched={matched})")

    conn.commit()
    remaining = conn.execute(
        "SELECT COUNT(*) as cnt FROM cards WHERE language=? AND (name_en IS NULL OR name_en = '')", (language,)
    ).fetchone()["cnt"]
    print(f"  Phash backfill matched {matched} cards.")
    print(f"  Remaining without English name: {remaining}")


def fetch_tcgdex_sets(tcgdex_base: str = TCGDEX_API, language_label: str = "Japanese") -> list[dict]:
    """Fetch the list of all sets from TCGdex for a given language."""
    print(f"  Fetching {language_label} set list from TCGdex...")
    resp = SESSION.get(f"{tcgdex_base}/sets", timeout=30)
    resp.raise_for_status()
    sets = resp.json()
    print(f"  Found {len(sets)} {language_label} sets.")
    return sets


def fetch_en_set_lookup() -> dict[str, dict]:
    """Fetch all English sets from TCGdex and build a lookup by lowercase ID.

    Returns a dict mapping lowercase set_id -> {name, symbol, logo, serie_id}.
    """
    print("  Fetching English set data from TCGdex for translations...")
    try:
        resp = SESSION.get(f"{TCGDEX_EN_API}/sets", timeout=30)
        resp.raise_for_status()
        en_sets = resp.json()
    except Exception as e:
        print(f"  Warning: could not fetch English sets: {e}")
        return {}

    lookup: dict[str, dict] = {}
    for s in en_sets:
        sid = s.get("id", "").lower()
        lookup[sid] = {
            "name": s.get("name", ""),
            "symbol": s.get("symbol"),
            "logo": s.get("logo"),
        }
    print(f"  Built English lookup with {len(lookup)} sets.")
    return lookup


# English translations for Japanese series (era) names
_JA_SERIES_TRANSLATIONS: dict[str, str] = {
    "ポケットモンスターカードゲーム": "Pokemon Card Game (Base)",
    "ポケモンカード★neo": "Neo",
    "VS": "VS",
    "web": "Web",
    "ポケモンカードe": "Pokemon Card e",
    "ADV": "EX Ruby & Sapphire",
    "PCG": "EX Series",
    "LEGEND": "HeartGold & SoulSilver",
    "XY": "XY",
    "XY BREAK": "XY BREAK",
    "サン＆ムーン": "Sun & Moon",
    "剣と盾": "Sword & Shield",
    "ポケモンカードゲーム MEGA": "Mega Evolution",
    "ポケモンカードゲーム スカーレット&バイオレット": "Scarlet & Violet",
}

# English translations for Chinese (Traditional) series (era) names
_CH_SERIES_TRANSLATIONS: dict[str, str] = {
    "寶可夢卡牌遊戲": "Pokemon Card Game (Base)",
    "太陽＆月亮": "Sun & Moon",
    "劍＆盾": "Sword & Shield",
    "朱＆紫": "Scarlet & Violet",
    "XY": "XY",
    "XY BREAK": "XY BREAK",
}


# Hardcoded English translations for Japanese sets whose IDs don't match
# any English TCGdex ID. Covers sets that actually have card data in TCGdex.
_JA_SET_TRANSLATIONS: dict[str, str] = {
    # Base era (Bulbapedia: List of Japanese Pokemon TCG expansions)
    "PMCG1": "Expansion Pack",
    "PMCG2": "Jungle",
    "PMCG3": "Mystery of the Fossils",
    "PMCG4": "Team Rocket",
    "PMCG5": "Leaders' Stadium",
    "PMCG6": "Challenge from the Darkness",
    # e-Card era
    "E1": "Base Expansion Pack",
    "E2": "The Town on No Map",
    "E3": "Wind from the Sea",
    "E4": "Split Earth",
    "E5": "Mysterious Mountains",
    # ADV era
    "ADV1": "Expansion Pack (ADV)",
    "ADV2": "Miracle of the Desert",
    "ADV3": "Rulers of the Heavens",
    "ADV4": "Magma vs Aqua: Two Ambitions",
    "ADV5": "Undone Seal",
    # PCG era
    "PCG1": "Flight of Legends",
    "PCG2": "Clash of the Blue Sky",
    "PCG3": "Rocket Gang Strikes Back",
    "PCG4": "Golden Sky, Silvery Ocean",
    "PCG5": "Mirage Forest",
    "PCG6": "Holon Research Tower",
    "PCG7": "Holon Phantoms",
    "PCG8": "Miracle Crystal",
    "PCG9": "Offense and Defense of the Furthest Ends",
    "PCG10": "World Champions Pack",
    # VS era
    "VS1": "Pokemon Card VS",
    # Web era
    "web1": "Pokemon Card Web",
    # DPt / LEGEND era
    "L1a": "HeartGold Collection",
    "L1b": "SoulSilver Collection",
    "L2": "Reviving Legends",
    "LL": "Lost Link",
    "L3": "Clash at the Summit",
    # XY era (JP)
    "XY1a": "Collection X",
    "XY1b": "Collection Y",
    "XY2": "Wild Blaze",
    "XY3": "Rising Fist",
    "XY4": "Phantom Gate",
    "XY5a": "Gaia Volcano / Tidal Storm",
    "XY6": "Emerald Break",
    "XY7": "Bandit Ring",
    "XY8a": "Blue Shock",
    "XY8b": "Red Flash",
    "XY9": "Rage of the Broken Heavens",
    "XY10": "Awakening Psychic King",
    "XY11a": "Cruel Traitor / Explosive Fighter",
    "CP1": "Double Crisis",
    "CP2": "Legendary Shine Collection",
    "CP3": "PokeKyun Collection",
    "CP4": "Premium Champion Pack",
    "CP5": "Mythical & Legendary Dream Shine Collection",
    "CP6": "Expansion Pack 20th Anniversary",
    # SM era (JP)
    "SM0": "Pikachu's New Friends",
    "SM1S": "Collection Sun",
    "SM1M": "Collection Moon",
    "SM1+": "Strength Expansion Pack Sun & Moon",
    "SM2K": "Islands Await You",
    "SM2L": "Alolan Moonlight",
    "sm2+": "Facing a New Trial",
    "SM3N": "Darkness that Consumes Light",
    "SM3H": "To Have Seen the Battle Rainbow",
    "SM3+": "Shining Legends",
    "SM4A": "Ultra Sun & Ultra Moon: Ultradimensional Beasts",
    "SM4S": "Ultra Sun & Ultra Moon: Awakened Heroes",
    "SM4+": "GX Battle Boost",
    "SM5M": "Ultra Moon",
    "SM5S": "Ultra Sun",
    "SM5+": "Ultra Force",
    "SM6": "Forbidden Light",
    "SM6a": "Dragon Storm",
    "SM6b": "Champion Road",
    "SM7": "Charisma of the Wrecked Sky",
    "SM7a": "Thunderclap Spark",
    "SM7b": "Fairy Rise",
    "SM8": "Super Burst Impact",
    "SM8a": "Dark Order",
    "SM8b": "GX Ultra Shiny",
    "SM9": "Tag Bolt",
    "SM9a": "Night Unison",
    "SM9b": "Full Metal Wall",
    "SM10": "Double Blaze",
    "sn10a": "GG End",
    "SM10b": "Sky Legend",
    "SMP2": "Detective Pikachu",
    "sn11": "Miracle Twin",
    "SM11a": "Remix Bout",
    "SM11b": "Dream League",
    "SM12": "Alter Genesis",
    "SM12a": "Tag All Stars",
    # Sword & Shield era (JP)
    "S1H": "Shield",
    "S1W": "Sword",
    "S1a": "VMAX Rising",
    "S2": "Rebellion Crash",
    "S2a": "Explosive Walker",
    "S3": "Infinity Zone",
    "S3a": "Legendary Heartbeat",
    "S4": "Astonishing Volt Tackle",
    "S4a": "Shiny Star V",
    "S5I": "Single Strike Master",
    "S5R": "Rapid Strike Master",
    "S5a": "Matchless Fighters",
    "S6H": "Silver Lance",
    "S6K": "Jet-Black Spirit",
    "S6a": "Eevee Heroes",
    "S7D": "Skyscraping Perfect",
    "S7R": "Blue Sky Stream",
    "S8": "Fusion Arts",
    "S8a": "25th Anniversary Collection",
    "S8b": "VMAX Climax",
    "S9": "Star Birth",
    "S9a": "Battle Region",
    "S10P": "Space Juggler",
    "S10D": "Time Gazer",
    "S10a": "Dark Phantasma",
    "S10b": "Pokemon GO",
    "S11": "Lost Abyss",
    "S11a": "Incandescent Arcana",
    "S12": "Paradigm Trigger",
    "S12a": "VSTAR Universe",
    # SV era (JP) — most match via zero-padding, but sub-sets don't
    "SV1S": "Scarlet ex",
    "SV1V": "Violet ex",
    "sv1a": "Triplet Beat",
    "SV2P": "Snow Hazard",
    "SV2D": "Clay Burst",
    "SV2a": "Pokemon Card 151",
    "SV3a": "Raging Surf",
    "SV4K": "Ancient Roar",
    "SV4M": "Future Flash",
    "SV4a": "Shiny Treasure ex",
    "SV5K": "Wild Force",
    "SV5M": "Cyber Judge",
    "SV5a": "Crimson Haze",
    "SV6a": "Night Wanderer",
    "SV7a": "Paradise Dragona",
    "SV8a": "Terastal Fest ex",
    "SV9a": "Super Electric Breaker",
    "SV11B": "Black Bolt",
    "SV11W": "White Flare",
    "SVK": "Deck Build Box Stellar Miracle",
    "SVLN": "Starter Set Stellar Sylveon ex",
    "SVLS": "Starter Set Stellar Ceruledge ex",
    # Mega Evolution era
    "M1S": "Mega Symphonia",
    "M3": "Nihil Zero",
}


def match_en_set(ja_set_id: str, en_lookup: dict[str, dict]) -> dict | None:
    """Try to find the English equivalent for a Japanese set ID.

    Tries: exact match, lowercase, zero-padded digits, then hardcoded fallback.
    """
    lowered = ja_set_id.lower()

    # Direct match (handles neo1, neo2, etc.)
    if lowered in en_lookup:
        return en_lookup[lowered]

    # Try zero-padding trailing digits: SV8 -> sv08, SV1 -> sv01
    import re

    m = re.match(r"^([a-z]+)(\d+)([a-z]?)$", lowered)
    if m:
        prefix, num, suffix = m.groups()
        padded = f"{prefix}{num.zfill(2)}{suffix}"
        if padded in en_lookup:
            return en_lookup[padded]
        # Try with dot notation: SV3.5 style
        if suffix:
            dotted = f"{prefix}{num.zfill(2)}.5{suffix}"
            if dotted in en_lookup:
                return en_lookup[dotted]

    # Hardcoded fallback for Japan-exclusive sets
    if ja_set_id in _JA_SET_TRANSLATIONS:
        return {"name": _JA_SET_TRANSLATIONS[ja_set_id], "symbol": None, "logo": None}

    return None


def fetch_tcgdex_set_detail(set_id: str, tcgdex_base: str = TCGDEX_API) -> dict:
    """Fetch full set detail including card list from TCGdex."""
    resp = SESSION.get(f"{tcgdex_base}/sets/{set_id}", timeout=30)
    resp.raise_for_status()
    return resp.json()


def fetch_tcgdex_card(card_id: str, tcgdex_base: str = TCGDEX_API) -> dict | None:
    """Fetch full card detail from TCGdex. Returns None on failure."""
    try:
        resp = SESSION.get(f"{tcgdex_base}/cards/{card_id}", timeout=30)
        resp.raise_for_status()
        return resp.json()
    except Exception:
        return None


def fetch_all_ja_cards(
    sets: list[dict],
    en_lookup: dict[str, dict],
    workers: int = 4,
    tcgdex_base: str = TCGDEX_API,
    language_label: str = "Japanese",
) -> list[dict]:
    """Fetch all cards from TCGdex for a given language, set by set."""
    all_cards = []
    en_matched = 0
    en_missed = 0
    empty_sets = 0

    for i, s in enumerate(sets):
        set_id = s["id"]
        set_name = s.get("name", set_id)

        # Resolve English translation + symbol for this set
        en_info = match_en_set(set_id, en_lookup)
        if en_info:
            en_matched += 1
        else:
            en_missed += 1
            continue

        try:
            detail = fetch_tcgdex_set_detail(set_id, tcgdex_base=tcgdex_base)
            card_stubs = detail.get("cards", [])
            if not card_stubs:
                empty_sets += 1
                continue

            card_ids = [c["id"] for c in card_stubs]

            # Fetch full card details in parallel
            fetched = []
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(fetch_tcgdex_card, cid, tcgdex_base): cid for cid in card_ids}
                for future in as_completed(futures):
                    card = future.result()
                    if card:
                        # Attach set-level info that may not be on the card
                        if "serie" not in card:
                            card["_serie_id"] = detail.get("serie", {}).get("id", "")
                            card["_serie_name"] = detail.get("serie", {}).get("name", "")
                        else:
                            card["_serie_id"] = card.get("serie", {}).get("id", "")
                            card["_serie_name"] = card.get("serie", {}).get("name", "")
                        card["_set"] = detail
                        # Attach English translation info
                        card["_en_set_name"] = en_info["name"] if en_info else None
                        card["_en_set_symbol"] = en_info.get("symbol") if en_info else None
                        fetched.append(card)

            all_cards.extend(fetched)
            en_label = f" -> {en_info['name']}" if en_info else ""
            print(f"  [{i + 1}/{len(sets)}] {set_name}{en_label}: {len(fetched)} cards (total: {len(all_cards)})")
        except requests.exceptions.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                print(f"  [{i + 1}/{len(sets)}] {set_name}: not found on TCGdex, skipping")
            else:
                print(f"  [{i + 1}/{len(sets)}] {set_name}: error {e}, skipping")
        except Exception as e:
            print(f"  [{i + 1}/{len(sets)}] {set_name}: error {e}, skipping")

        time.sleep(0.05)

    print(f"  English translations: {en_matched} matched, {en_missed} unmatched")
    if empty_sets:
        print(f"  Skipped {empty_sets} sets with no card data in TCGdex (data not yet populated upstream)")
    return all_cards


def _tcgdex_category_to_supertype(category: str | None) -> str | None:
    """Map TCGdex category to PokemonTCG supertype."""
    if not category:
        return None
    mapping = {"Pokemon": "Pokémon", "Trainer": "Trainer", "Energy": "Energy"}
    return mapping.get(category, category)


def insert_cards_ja(conn: sqlite3.Connection, cards: list[dict], language: str = "ja"):
    """Insert TCGdex card data into the database for a given language."""
    series_translations = _JA_SERIES_TRANSLATIONS if language == "ja" else _CH_SERIES_TRANSLATIONS
    label = {"ja": "Japanese", "ch": "Chinese"}.get(language, language)
    print(f"Inserting {len(cards)} {label} cards into database...")
    for card in cards:
        tcgdex_id = card.get("id", "")
        local_id = card.get("localId", "")
        set_detail = card.get("_set", {})
        set_id = set_detail.get("id", "")
        set_name = set_detail.get("name", "")
        card.get("_serie_id", "")
        serie_name_raw = card.get("_serie_name", "")
        serie_name = series_translations.get(serie_name_raw, serie_name_raw)
        card_count = set_detail.get("cardCount", {})

        # English translation + symbol (attached during fetch)
        en_set_name = card.get("_en_set_name")
        en_set_symbol = card.get("_en_set_symbol")

        # Build image URLs from TCGdex asset pattern
        image_base = card.get("image")
        image_large = f"{image_base}/high.png" if image_base else None
        image_small = f"{image_base}/low.png" if image_base else None

        conn.execute(
            """INSERT INTO cards (
                id, name, number, set_id, set_name, set_series,
                set_printed_total, set_total, set_release_date,
                rarity, supertype, subtypes,
                hp, types, artist, flavor_text, evolves_from,
                image_url_small, image_url_large,
                tcgplayer_url, tcgplayer_price_market, tcgplayer_price_low,
                tcgplayer_price_mid, tcgplayer_price_high,
                tcgplayer_prices_json, national_pokedex_numbers,
                legalities, rules, attacks_json, weaknesses_json,
                resistances_json, retreat_cost, set_ptcgo_code, language,
                set_symbol_url
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name, number=excluded.number,
                set_id=excluded.set_id, set_name=excluded.set_name,
                set_series=excluded.set_series, set_printed_total=excluded.set_printed_total,
                set_total=excluded.set_total, set_release_date=excluded.set_release_date,
                rarity=excluded.rarity,
                supertype=excluded.supertype, subtypes=excluded.subtypes,
                hp=excluded.hp, types=excluded.types,
                artist=excluded.artist, flavor_text=excluded.flavor_text,
                evolves_from=excluded.evolves_from,
                image_url_small=COALESCE(excluded.image_url_small, cards.image_url_small),
                image_url_large=COALESCE(excluded.image_url_large, cards.image_url_large),
                attacks_json=excluded.attacks_json, weaknesses_json=excluded.weaknesses_json,
                resistances_json=excluded.resistances_json, retreat_cost=excluded.retreat_cost,
                language=excluded.language,
                set_symbol_url=excluded.set_symbol_url
            """,
            (
                f"{language}-{tcgdex_id}",
                card.get("name", ""),
                local_id,
                set_id,
                en_set_name or set_name,
                serie_name,
                card_count.get("official"),
                card_count.get("total"),
                set_detail.get("releaseDate"),
                card.get("rarity"),
                _tcgdex_category_to_supertype(card.get("category")),
                json.dumps((card.get("stage") and [card["stage"]]) or []),
                str(card["hp"]) if card.get("hp") else None,
                json.dumps(card.get("types") or []),
                card.get("illustrator"),
                card.get("description"),
                card.get("evolveFrom"),
                image_small,
                image_large,
                None,  # tcgplayer_url
                None,  # tcgplayer_price_market
                None,  # tcgplayer_price_low
                None,  # tcgplayer_price_mid
                None,  # tcgplayer_price_high
                None,  # tcgplayer_prices_json
                json.dumps(card.get("dexId") or []),
                json.dumps(card.get("legal") or {}),
                json.dumps(card.get("rules") or []),
                json.dumps(card.get("attacks") or []),
                json.dumps(card.get("weaknesses") or []),
                json.dumps(card.get("resistances") or []),
                card.get("retreat"),
                "",  # set_ptcgo_code
                language,
                en_set_symbol,
            ),
        )
    conn.commit()
    print(f"  Inserted {len(cards)} Japanese cards.")


# TODO: ~205 TCGCSV-sourced cards have TCGPlayer CDN image URLs that return 403.
# Mostly mcap, ppsc, wcd, smk1, and a few ble/dpp/ppp/sample cards.
# Fix: after download_all_images(), find cards with failed downloads and try to
# cross-reference their card number against other sets (e.g. mcap-175 can use
# me2pt5-175's image since it's the same card art). Could also try the TCGCSV
# product page URL to scrape an alternative image source.


def download_all_images(conn: sqlite3.Connection, images_dir: Path, workers: int = 8):
    """Download all card images in parallel."""
    images_dir.mkdir(parents=True, exist_ok=True)

    rows = conn.execute("SELECT id, image_url_large FROM cards WHERE image_url_large IS NOT NULL").fetchall()
    total = len(rows)

    # Filter out already-downloaded
    to_download = []
    for row in rows:
        filepath = images_dir / f"{row['id'].replace('/', '_')}.png"
        if not filepath.exists() or filepath.stat().st_size == 0:
            to_download.append(row)

    already = total - len(to_download)
    print(f"Downloading card images: {len(to_download)} remaining ({already} already cached), {workers} workers...")

    if not to_download:
        print("  All images already downloaded.")
        return

    success = 0
    failed = 0

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(download_image, row["id"], row["image_url_large"], images_dir): row["id"] for row in to_download
        }

        for i, future in enumerate(as_completed(futures)):
            _card_id, ok = future.result()
            if ok:
                success += 1
            else:
                failed += 1

            done = i + 1
            if done % 200 == 0 or done == len(to_download):
                print(f"  Progress: {done}/{len(to_download)} (success={success}, failed={failed})")

    print(f"  Done. Downloaded {success}, failed {failed}, previously cached {already}.")


def compute_all_hashes(conn: sqlite3.Connection, images_dir: Path):
    """Compute perceptual hashes for all cards that don't have one yet.

    Retired rows are skipped: their NULL hashes are deliberate (they duplicate a
    real card, so indexing them would put two rows in the tree for one picture),
    and a plain gap-fill would put them straight back in.
    """
    from scripts.fetch_gem_packs import RETIRED_CARD_IDS

    retired = tuple(RETIRED_CARD_IDS)
    not_retired = f"id NOT IN ({','.join('?' for _ in retired)})"

    rows = conn.execute(
        f"SELECT id, image_url_large FROM cards WHERE phash IS NULL AND image_url_large IS NOT NULL AND {not_retired}",
        retired,
    ).fetchall()
    print(f"Computing perceptual hashes for {len(rows)} cards...")

    if not rows:
        print("  All cards already hashed.")
        return

    updated = 0
    failed = 0

    for i, row in enumerate(rows):
        card_id = row["id"]
        filepath = images_dir / f"{card_id.replace('/', '_')}.png"

        img = None
        if filepath.exists() and filepath.stat().st_size > 0:
            with contextlib.suppress(Exception):
                img = Image.open(filepath).convert("RGB")

        if img is None:
            url = row["image_url_large"]
            if url:
                try:
                    resp = SESSION.get(url, timeout=30)
                    resp.raise_for_status()
                    img = Image.open(BytesIO(resp.content)).convert("RGB")
                except Exception:
                    pass

        if img is None:
            failed += 1
            continue

        try:
            phash, pr, pg, pb = compute_artwork_phash(img)
            conn.execute(
                "UPDATE cards SET phash=?, phash_r=?, phash_g=?, phash_b=? WHERE id=?",
                (phash, pr, pg, pb, card_id),
            )
            updated += 1
        except Exception as e:
            print(f"  Hash failed for {card_id}: {e}")
            failed += 1

        if (i + 1) % 500 == 0:
            conn.commit()
            print(f"  Progress: {i + 1}/{len(rows)} (hashed={updated}, failed={failed})")

    conn.commit()
    print(f"  Done. Hashed {updated}, failed {failed}.")

    # Compute dhash for cards missing it
    rows_d = conn.execute(
        f"SELECT id, image_url_large FROM cards WHERE dhash IS NULL AND image_url_large IS NOT NULL AND {not_retired}",
        retired,
    ).fetchall()
    print(f"Computing difference hashes for {len(rows_d)} cards...")

    if not rows_d:
        print("  All cards already have dhash.")
    else:
        updated_d = 0
        failed_d = 0

        for i, row in enumerate(rows_d):
            card_id = row["id"]
            filepath = images_dir / f"{card_id.replace('/', '_')}.png"

            img = None
            if filepath.exists() and filepath.stat().st_size > 0:
                with contextlib.suppress(Exception):
                    img = Image.open(filepath).convert("RGB")

            if img is None:
                url = row["image_url_large"]
                if url:
                    try:
                        resp = SESSION.get(url, timeout=30)
                        resp.raise_for_status()
                        img = Image.open(BytesIO(resp.content)).convert("RGB")
                    except Exception:
                        pass

            if img is None:
                failed_d += 1
                continue

            try:
                dhash, dr, dg, db = compute_artwork_dhash(img)
                conn.execute(
                    "UPDATE cards SET dhash=?, dhash_r=?, dhash_g=?, dhash_b=? WHERE id=?",
                    (dhash, dr, dg, db, card_id),
                )
                updated_d += 1
            except Exception as e:
                print(f"  dhash failed for {card_id}: {e}")
                failed_d += 1

            if (i + 1) % 500 == 0:
                conn.commit()
                print(f"  Progress: {i + 1}/{len(rows_d)} (hashed={updated_d}, failed={failed_d})")

        conn.commit()
        print(f"  Done. dhashed {updated_d}, failed {failed_d}.")

    # Compute hue_phash for cards missing it
    rows_h = conn.execute(
        "SELECT id, image_url_large FROM cards WHERE hue_phash IS NULL AND phash IS NOT NULL "
        f"AND image_url_large IS NOT NULL AND {not_retired}",
        retired,
    ).fetchall()
    print(f"Computing hue phashes for {len(rows_h)} cards...")

    if not rows_h:
        print("  All cards already have hue_phash.")
    else:
        updated_h = 0
        failed_h = 0

        for i, row in enumerate(rows_h):
            card_id = row["id"]
            filepath = images_dir / f"{card_id.replace('/', '_')}.png"

            img = None
            if filepath.exists() and filepath.stat().st_size > 0:
                with contextlib.suppress(Exception):
                    img = Image.open(filepath).convert("RGB")

            if img is None:
                url = row["image_url_large"]
                if url:
                    try:
                        resp = SESSION.get(url, timeout=30)
                        resp.raise_for_status()
                        img = Image.open(BytesIO(resp.content)).convert("RGB")
                    except Exception:
                        pass

            if img is None:
                failed_h += 1
                continue

            try:
                hue_hash = compute_artwork_hue_phash(img)
                conn.execute(
                    "UPDATE cards SET hue_phash=? WHERE id=?",
                    (hue_hash, card_id),
                )
                updated_h += 1
            except Exception as e:
                print(f"  hue_phash failed for {card_id}: {e}")
                failed_h += 1

            if (i + 1) % 500 == 0:
                conn.commit()
                print(f"  Progress: {i + 1}/{len(rows_h)} (hashed={updated_h}, failed={failed_h})")

        conn.commit()
        print(f"  Done. hue_phash {updated_h}, failed {failed_h}.")


def fix_mismatched_image_urls(conn: sqlite3.Connection):
    """Fix image URLs where the card number embedded in the URL doesn't match the actual card number.

    Gap-filled cards sometimes inherit the image URL of a same-name card with a
    different number (e.g. SVE card 23 gets SVE card 7's image URL because both
    are "Basic Darkness Energy").  The local image files and hashes are typically
    correct (downloaded from the right source), but the stored URL is wrong,
    which breaks the frontend display.

    Tries the correct pokemontcg.io URL first; if it 404s, falls back to the
    TCGPlayer CDN URL derived from the card's tcgplayer_url product ID.
    """
    import re as _re

    print("Fixing mismatched image URLs...")

    rows = conn.execute(
        "SELECT id, number, set_id, image_url_small, image_url_large, tcgplayer_url "
        "FROM cards WHERE image_url_small LIKE '%images.pokemontcg.io%'"
    ).fetchall()

    fixed = 0
    for row in rows:
        url = row["image_url_small"] or ""
        card_number = row["number"]
        set_id = row["set_id"]

        m = _re.search(r"/([^/]+)\.png$", url)
        if not m:
            continue
        url_number = m.group(1)

        try:
            if int(url_number) == int(card_number):
                continue
        except (ValueError, TypeError):
            if url_number == card_number:
                continue

        correct_small = f"https://images.pokemontcg.io/{set_id}/{card_number}.png"
        correct_large = f"https://images.pokemontcg.io/{set_id}/{card_number}_hires.png"

        try:
            resp = SESSION.head(correct_small, timeout=5)
            if resp.status_code == 404:
                tcg_url = row["tcgplayer_url"] or ""
                pid_match = _re.search(r"/product/(\d+)", tcg_url)
                if pid_match:
                    pid = pid_match.group(1)
                    correct_small = f"https://tcgplayer-cdn.tcgplayer.com/product/{pid}_200w.jpg"
                    correct_large = f"https://tcgplayer-cdn.tcgplayer.com/product/{pid}_400w.jpg"
                else:
                    continue
        except Exception:
            continue

        conn.execute(
            "UPDATE cards SET image_url_small = ?, image_url_large = ? WHERE id = ?",
            (correct_small, correct_large, row["id"]),
        )
        fixed += 1

    conn.commit()
    print(f"  Fixed {fixed} mismatched image URLs (out of {len(rows)} pokemontcg.io cards).")


_REPRINT_SET_IDS = frozenset(
    {
        "mcap",
        "ppsc",
        "ppp",
        "ttbb",
        "ttbb23",
        "ttbb24",
    }
)


def validate_reprint_productids(conn: sqlite3.Connection) -> int:
    """Self-check: warn about reprint/bundle rows whose stored productId
    disagrees with the TCGCSV (name, number) -> productId truth.

    Number-keyed reprint sets can collide two distinct cards on one number
    (Mimikyu 037/091 vs Lampent 037/167), and a bad seed can attach the wrong
    product to a row. This surfaces that regression at build time instead of
    shipping a card that renders/identifies as the wrong species. Never raises.
    """
    from app.services.tcgcsv_api import fetch_group_products
    from scripts.fix_reprint_image_url_collisions import _group_id_for, find_productid_misalignments

    total = 0
    for set_id in sorted(_REPRINT_SET_IDS):
        try:
            group_id = _group_id_for(set_id)
            if not group_id:
                continue
            products = fetch_group_products(group_id)
        except Exception as e:
            print(f"  {set_id}: productId self-check skipped ({e})")
            continue
        rows = conn.execute(
            "SELECT id, name, number, tcgplayer_url FROM cards WHERE set_id = ? AND language = 'en'",
            (set_id,),
        ).fetchall()
        bad = find_productid_misalignments(rows, products)
        total += len(bad)
        for m in bad:
            print(
                f"  ⚠ {set_id} {m['id']} {m['name']!r} num={m['number']}: "
                f"stored pid {m['stored_pid']} != correct {m['correct_pid']}"
            )
    if total:
        print(
            f"  ⚠ {total} misaligned reprint row(s) — fix with: "
            f"python -m scripts.fix_reprint_image_url_collisions --repair-wrong-image <set_id>"
        )
    else:
        print("  productId alignment OK (no misaligned reprint rows).")
    return total


def fix_reprint_set_images(conn: sqlite3.Connection):
    """Fix image URLs for reprint/promo sets by matching to original set cards.

    Reprint sets (Trick or Trade, etc.) often get imported with image URLs
    pointing to the wrong original printing.  This step finds the correct
    original by comparing phash values and copies that card's image URL.
    """
    print("Fixing reprint set image URLs...")
    images_dir = Path(__file__).parent.parent / "data" / "card_images"
    reprint_cards = conn.execute(
        "SELECT id, name, number, set_id, phash, image_url_small, image_url_large "
        "FROM cards WHERE set_id IN ({}) AND phash IS NOT NULL".format(",".join("?" for _ in _REPRINT_SET_IDS)),
        list(_REPRINT_SET_IDS),
    ).fetchall()

    if not reprint_cards:
        print("  No reprint set cards found.")
        return

    def _base_name(name: str) -> str:
        name = re.sub(r"\s*\(.*\)", "", name)
        name = re.sub(r"\s*-\s*\d+/\d+\s*$", "", name)
        return name.strip()

    fixed = 0
    for card in reprint_cards:
        # A card that already has its own downloaded image needs no donor —
        # borrowing a same-name neighbour here is how ttbb/mcap rows ended up
        # showing a different printing's photo (e.g. ttbb23-62 -> mcd23-6).
        own_path = images_dir / (card["id"].replace("/", "_") + ".png")
        if own_path.exists():
            own_url = f"/card-images/{card['id']}.png"
            if card["image_url_small"] != own_url or card["image_url_large"] != own_url:
                conn.execute(
                    "UPDATE cards SET image_url_small = ?, image_url_large = ? WHERE id = ?",
                    (own_url, own_url, card["id"]),
                )
                fixed += 1
            continue

        bname = _base_name(card["name"])
        candidates = conn.execute(
            "SELECT id, phash, image_url_small, image_url_large FROM cards "
            "WHERE (name = ? OR name LIKE ?) AND language = 'en' "
            "AND set_id NOT IN ({}) "
            "AND phash IS NOT NULL AND image_url_small IS NOT NULL AND image_url_small != ''".format(
                ",".join("?" for _ in _REPRINT_SET_IDS)
            ),
            [bname, bname + "%", *_REPRINT_SET_IDS],
        ).fetchall()

        if not candidates:
            continue

        card_hash = imagehash.hex_to_hash(card["phash"])
        best, best_dist = None, 999
        for c in candidates:
            try:
                d = card_hash - imagehash.hex_to_hash(c["phash"])
                if d < best_dist:
                    best_dist, best = d, c
            except (ValueError, TypeError):
                continue

        # Same artwork should hash near-identically; a distant "best" match is
        # a different printing and must not donate its image.
        if best_dist > 12:
            continue

        if best and best["image_url_small"] != card["image_url_small"]:
            conn.execute(
                "UPDATE cards SET image_url_small=?, image_url_large=? WHERE id=?",
                (best["image_url_small"], best["image_url_large"], card["id"]),
            )
            fixed += 1

    conn.commit()
    print(f"  Fixed {fixed} reprint set image URLs (out of {len(reprint_cards)} cards).")


CARD_BACK_PHASH = "9399c1a69ec9b368"
CARD_BACK_THRESHOLD = 20

_DONOR_QUERY = (
    "SELECT image_url_small, image_url_large FROM cards "
    "WHERE name = ? AND set_id != ? AND language = 'en' "
    "AND image_url_small IS NOT NULL AND image_url_small != '' "
    "AND image_url_small NOT LIKE '/card-images/%' "
    "LIMIT 1"
)


def _card_base_name(name: str) -> str:
    name = re.sub(r"\s*\(.*\)", "", name)
    name = re.sub(r"\s*-\s*\d+/\d+\s*$", "", name)
    name = re.sub(r"^Basic\s+", "", name)
    name = re.sub(r"\s*-\s+MEE\d+$", "", name)
    return name.strip()


def _find_image_donor(
    conn: sqlite3.Connection,
    card_id: str,
    name: str,
) -> tuple[str, str] | None:
    set_id = card_id.split("-")[0]
    row = conn.execute(_DONOR_QUERY, (name, set_id)).fetchone()
    if row:
        return (row["image_url_small"], row["image_url_large"])
    base = _card_base_name(name)
    if base != name:
        row = conn.execute(_DONOR_QUERY, (base, set_id)).fetchone()
        if row:
            return (row["image_url_small"], row["image_url_large"])
    return None


def fix_cardback_placeholder_images(conn: sqlite3.Connection):
    """Replace TCGPlayer CDN card-back placeholder images with same-name donor images.

    Some gap-filled cards get product images from TCGPlayer that are just the
    generic card back instead of the actual card face.  Detects them via phash
    distance from a known card-back hash, then substitutes a same-name card's
    pokemontcg.io image URL when available.
    """
    try:
        import imagehash as _ih
    except ImportError:
        print("  Skipping card-back detection (imagehash not installed)")
        return

    print("Detecting card-back placeholder images...")
    back_hash = _ih.hex_to_hash(CARD_BACK_PHASH)

    rows = conn.execute(
        "SELECT id, name, image_url_small, image_url_large FROM cards WHERE image_url_small LIKE '%tcgplayer-cdn%'"
    ).fetchall()

    card_back_ids = []
    for row in rows:
        try:
            data = SESSION.get(row["image_url_large"], timeout=5).content
            import io as _io

            from PIL import Image as _Image

            img = _Image.open(_io.BytesIO(data))
            dist = back_hash - _ih.phash(img)
            if dist < CARD_BACK_THRESHOLD:
                card_back_ids.append(row["id"])
        except Exception:
            pass

    print(f"  Found {len(card_back_ids)} card-back placeholders out of {len(rows)} TCGPlayer CDN images")

    name_lookup = {}
    for row in rows:
        if row["id"] in card_back_ids:
            name_lookup[row["id"]] = row["name"]

    fixed = 0
    no_donor = 0
    for card_id in card_back_ids:
        name = name_lookup.get(card_id, "")
        donor = _find_image_donor(conn, card_id, name)
        if donor:
            conn.execute(
                "UPDATE cards SET image_url_small = ?, image_url_large = ? WHERE id = ?",
                (donor[0], donor[1], card_id),
            )
            fixed += 1
        else:
            conn.execute(
                "UPDATE cards SET image_url_small = '', image_url_large = '' WHERE id = ?",
                (card_id,),
            )
            no_donor += 1

    conn.commit()
    print(f"  Fixed {fixed} card-back placeholders via donor images ({no_donor} with no donor)")


def fix_missing_local_images(conn: sqlite3.Connection, images_dir: Path | None = None):
    """Replace /card-images/ URLs with donor images when the local file doesn't exist."""
    if images_dir is None:
        images_dir = Path(__file__).parent.parent / "data" / "card_images"

    rows = conn.execute(
        "SELECT id, name, image_url_small FROM cards WHERE image_url_small LIKE '/card-images/%'"
    ).fetchall()

    missing = []
    for row in rows:
        filename = row["id"].replace("/", "_") + ".png"
        if not (images_dir / filename).exists():
            missing.append(row)

    if not missing:
        print(f"  All {len(rows)} local image paths have files on disk.")
        return

    print(f"  {len(missing)}/{len(rows)} local image paths missing files — finding donors...")

    fixed = 0
    cleared = 0
    for row in missing:
        donor = _find_image_donor(conn, row["id"], row["name"])
        if donor:
            conn.execute(
                "UPDATE cards SET image_url_small = ?, image_url_large = ? WHERE id = ?",
                (donor[0], donor[1], row["id"]),
            )
            fixed += 1
        else:
            conn.execute(
                "UPDATE cards SET image_url_small = '', image_url_large = '' WHERE id = ?",
                (row["id"],),
            )
            cleared += 1

    conn.commit()
    print(f"  Fixed {fixed} via donor images, cleared {cleared} with no donor")


def main():
    parser = argparse.ArgumentParser(description="Build Pokemon card database")
    parser.add_argument("--skip-fetch", action="store_true", help="Skip fetching card data from GitHub")
    parser.add_argument("--skip-images", action="store_true", help="Skip downloading card images")
    parser.add_argument("--skip-hashes", action="store_true", help="Skip computing perceptual hashes")
    parser.add_argument("--workers", type=int, default=8, help="Image download thread count")
    parser.add_argument(
        "--language",
        choices=["en", "ja", "ch", "all"],
        default="en",
        help="Which language(s) to fetch: en (English), ja (Japanese), ch (Chinese), all",
    )
    args = parser.parse_args()

    fetch_en = args.language in ("en", "all")
    fetch_ja = args.language in ("ja", "all")
    fetch_ch = args.language in ("ch", "all")

    print("=== Pokemon Card Database Builder ===")
    langs = []
    if fetch_en:
        langs.append("English (GitHub)")
    if fetch_ja:
        langs.append("Japanese (TCGdex + Limitless TCG + TCGCSV)")
    if fetch_ch:
        langs.append("Chinese (Gem Pack)")
    print(f"  Languages: {', '.join(langs)}\n")

    print("Step 1: Initialize database...")
    init_db()

    conn = get_connection()
    existing = conn.execute("SELECT COUNT(*) as cnt FROM cards").fetchone()["cnt"]

    if existing > 0:
        print(f"  Database already has {existing} cards. Will update.\n")
    else:
        print("  Empty database. Full import needed.\n")

    if not args.skip_fetch and fetch_en:
        print("Step 2a: Fetch English card data from GitHub...")
        sets = fetch_sets()
        cards = fetch_all_cards_from_github(sets)
        print(f"\n  Fetched {len(cards)} cards across {len(sets)} sets.\n")

        print("Step 3a: Insert English cards into database...")
        insert_cards(conn, cards)

        print("\nStep 3a-sup: Fetch supplemental English sets from TCGCSV...")
        tcgcsv_cards = fetch_tcgcsv_supplemental_cards(conn)
        if tcgcsv_cards:
            insert_cards(conn, tcgcsv_cards)
            print(f"  Added {len(tcgcsv_cards)} supplemental cards from TCGCSV.")
        else:
            print("  No new supplemental sets to add.")

        print("\nStep 3a-split: Fetch split trainer-kit sets from TCGCSV...")
        split_cards = fetch_tcgcsv_split_trainer_kits(conn)
        if split_cards:
            insert_cards(conn, split_cards)
            print(f"  Added {len(split_cards)} split trainer-kit cards from TCGCSV.")
        else:
            print("  No new split trainer-kit sets to add.")

        print("\nStep 3a-gap: Fill gaps in existing sets from TCGCSV...")
        gap_cards = fetch_tcgcsv_gap_fill_cards(conn)
        if gap_cards:
            insert_cards(conn, gap_cards)
            gap_set_ids = {c["set"]["id"] for c in gap_cards}
            for sid in gap_set_ids:
                conn.execute("DELETE FROM set_price_cache WHERE set_id = ?", (sid,))
            conn.commit()
            print(f"  Added {len(gap_cards)} gap-fill cards from TCGCSV.")
        else:
            print("  No gap-fill cards needed.")

        print("\nStep 3a-universal: Universal gap-fill across ALL sets...")
        universal_cards = fetch_tcgcsv_universal_gap_fill(conn)
        if universal_cards:
            insert_cards(conn, universal_cards)
            # Invalidate price cache for gap-filled sets so prices are re-fetched
            uni_set_ids = {c["set"]["id"] for c in universal_cards}
            for sid in uni_set_ids:
                conn.execute("DELETE FROM set_price_cache WHERE set_id = ?", (sid,))
            conn.commit()
            print(f"  Added {len(universal_cards)} cards via universal gap-fill.")
        else:
            print("  No additional gaps found.")

        print("\nStep 3a-energy: Import energy reprints with colliding numbers...")
        energy_reprint_cards = fetch_energy_reprint_cards(conn)
        if energy_reprint_cards:
            insert_cards(conn, energy_reprint_cards)
            conn.commit()
            print(f"  Added {len(energy_reprint_cards)} energy reprint cards under SVE.")
        else:
            print("  No energy reprints to import.")
    elif fetch_en:
        print("Step 2a-3a: Skipping English fetch (--skip-fetch)")

    if not args.skip_fetch and fetch_ja:
        # Primary: TCGdex (full metadata + high-res images)
        print("\nStep 2b: Fetch Japanese card data from TCGdex (primary)...")
        en_lookup = fetch_en_set_lookup()
        tcgdex_sets = fetch_tcgdex_sets()
        ja_cards_tcgdex = fetch_all_ja_cards(tcgdex_sets, en_lookup, workers=args.workers)
        print(f"\n  Fetched {len(ja_cards_tcgdex)} Japanese cards from TCGdex.\n")

        print("Step 3b: Insert TCGdex Japanese cards into database...")
        insert_cards_ja(conn, ja_cards_tcgdex)

        # Supplemental: Limitless (fills gaps for sets not in TCGdex)
        print("\nStep 2c: Fetch Japanese card data from Limitless TCG (supplemental)...")
        ja_cards_limitless, _set_names = fetch_all_limitless_ja_cards()
        print(f"\n  Fetched {len(ja_cards_limitless)} Japanese cards from Limitless.\n")

        print("Step 3c: Insert Limitless Japanese cards into database...")
        insert_cards_limitless(conn, ja_cards_limitless)

        print("\nStep 3d: Deduplicate Japanese cards...")
        deduplicate_ja_cards(conn)

        print("\nStep 3d-img: Backfill Limitless image URLs for JA cards missing images...")
        backfill_ja_limitless_images(conn)

        print("\nStep 3d-files: Reconcile JA image filenames after dedup...")
        reconcile_ja_image_filenames(conn, IMAGES_DIR)

        print("\nStep 3e: Backfill Japanese card metadata from TCGCSV...")
        backfill_ja_metadata_tcgcsv(conn)

        print("\nStep 3f: Backfill English names for Japanese cards...")
        backfill_name_en(conn)
    elif fetch_ja:
        print("Step 2b-3c: Skipping Japanese fetch (--skip-fetch)")

    if not args.skip_fetch and fetch_ch:
        print("\nStep 2d: Fetch Chinese Gem Pack card data...")
        from scripts.add_chinese_151_set import seed_chinese_151
        from scripts.fetch_gem_packs import download_gem_images, fetch_all_gem_packs, insert_gem_cards, retire_rows

        ch_cards = fetch_all_gem_packs(conn)
        print(f"\n  Fetched {len(ch_cards)} Chinese cards.\n")

        print("Step 3d-ch: Insert Chinese cards into database...")
        insert_gem_cards(conn, ch_cards, IMAGES_DIR)

        print("\nStep 3d-ch2: Retire Gem Pack rows the roster does not contain...")
        retire_rows(conn)

        print("\nStep 3d-ch3: Seed the Simplified-Chinese 151 set (CS151C)...")
        seed_chinese_151(conn, IMAGES_DIR)
    elif fetch_ch:
        print("Step 2d: Skipping Chinese fetch (--skip-fetch)")

    if not args.skip_images:
        print("\nStep 4: Download card images...")
        download_all_images(conn, IMAGES_DIR, workers=args.workers)
        if fetch_ch:
            print("\nStep 4-ch: Download Chinese card images...")
            from scripts.fetch_gem_packs import download_gem_images

            download_gem_images(conn, IMAGES_DIR, workers=args.workers)
    else:
        print("\nStep 4: Skipping image download (--skip-images)")

    if not args.skip_hashes:
        print("\nStep 5: Compute perceptual hashes...")
        compute_all_hashes(conn, IMAGES_DIR)
    else:
        print("\nStep 5: Skipping hash computation (--skip-hashes)")

    if fetch_en:
        print("\nStep 5b: Fix reprint set image URLs...")
        fix_reprint_set_images(conn)

        print("\nStep 5c: Fix mismatched image URLs...")
        fix_mismatched_image_urls(conn)

        print("\nStep 5d: Fix card-back placeholder images...")
        fix_cardback_placeholder_images(conn)

        print("\nStep 5e: Fix missing local image files...")
        fix_missing_local_images(conn, IMAGES_DIR)

        print("\nStep 5f: Validate reprint-set productId alignment...")
        validate_reprint_productids(conn)

    if fetch_ja:
        # Run the deterministic strategies (Pokedex map + known-name dictionary + set/number
        # cross-reference) FIRST so they own every card they can resolve. The phash fallback
        # below only fills genuine gaps -- otherwise a fuzzy image match (which can land on a
        # completely different species) would populate name_en and block these reliable
        # strategies, which only update rows WHERE name_en IS NULL.
        print("\nStep 6: Comprehensive English name backfill (Pokedex + known names + cross-ref)...")
        from scripts.backfill_ja_name_en import run_all_strategies

        run_all_strategies(conn, skip_api=True)

        print("\nStep 6b: Backfill remaining English names via phash matching...")
        backfill_name_en_phash(conn)

    final_count = conn.execute("SELECT COUNT(*) as cnt FROM cards").fetchone()["cnt"]
    hashed_count = conn.execute("SELECT COUNT(*) as cnt FROM cards WHERE phash IS NOT NULL").fetchone()["cnt"]
    en_count = conn.execute("SELECT COUNT(*) as cnt FROM cards WHERE language='en'").fetchone()["cnt"]
    ja_count = conn.execute("SELECT COUNT(*) as cnt FROM cards WHERE language='ja'").fetchone()["cnt"]
    ja_hashed = conn.execute("SELECT COUNT(*) as cnt FROM cards WHERE language='ja' AND phash IS NOT NULL").fetchone()[
        "cnt"
    ]
    ja_named = conn.execute("SELECT COUNT(*) as cnt FROM cards WHERE language='ja' AND name_en IS NOT NULL").fetchone()[
        "cnt"
    ]
    ch_count = conn.execute("SELECT COUNT(*) as cnt FROM cards WHERE language='ch'").fetchone()["cnt"]
    ch_hashed = conn.execute("SELECT COUNT(*) as cnt FROM cards WHERE language='ch' AND phash IS NOT NULL").fetchone()[
        "cnt"
    ]

    print("\n=== Complete ===")
    print(f"Total cards in database: {final_count} (EN: {en_count}, JA: {ja_count}, CH: {ch_count})")
    print(f"Cards with perceptual hashes: {hashed_count} (JA: {ja_hashed}/{ja_count}, CH: {ch_hashed}/{ch_count})")
    print(f"Japanese cards with English names: {ja_named}/{ja_count}")
    print(f"Database location: {DB_PATH}")

    conn.close()


if __name__ == "__main__":
    main()
