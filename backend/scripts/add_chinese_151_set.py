#!/usr/bin/env python3
"""Add the Simplified-Chinese "151" set (CS151C) to cards.db.

The mainline Simplified-Chinese 151 set (cards numbered X/151, e.g. Koffing
109/151) was missing from cards.db — the DB only held Gem Pack Chinese, so scans
of these cards force-matched to the wrong Gem Pack card.

No structured Simplified-Chinese source exists for it (tcgdex has only SM-era zh
sets with no card data; pokipair's Collect-151 images aren't number-keyed).  But
the base set is a 1:1 reprint of the English 151 set (sv3pt5) already in the DB:
cards #1-151 are the national-Pokédex Pokémon in order with **identical
artwork**.  Since phash is computed on the artwork crop (language-agnostic), the
English phash already matches a Chinese scan of the same card.

So this clones sv3pt5 #1-151 into language='ch' rows (set CS151C, number "N/151"),
reusing the English artwork hashes, with the Pokémon's Simplified-Chinese name from
PokéAPI (`zh-hans`).  tcgplayer prices are cleared (Chinese has none).  The display
image is the real Simplified-Chinese print from Cryst's Card Database
(tcg.mik.moe, set code 151C, 300x419 png) — the English scan was shown before that
source was found.

The set does not stop at 151.  Its 41 secret rares (152-192) are *not* the
English 152+ by number — the two runs order their secrets differently — so they
are matched to the English card by species, cloned from that base row, and then
given their own artwork hashes computed from the zh scan.  Cloning the hashes
would be wrong: a Special Illustration Rare shares nothing but the Pokémon with
the base card.

Idempotent (INSERT OR REPLACE on a fixed id scheme; secret rares that already
carry a hash are left alone).

Usage:
    python -m scripts.add_chinese_151_set --dry-run
    python -m scripts.add_chinese_151_set
    python -m scripts.add_chinese_151_set --verify
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

import imagehash
import numpy as np
import requests
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.db.database import get_connection
from scripts.cardbuild import mik
from scripts.cardbuild.image_hash import (
    compute_artwork_dhash,
    compute_artwork_hue_phash,
    compute_artwork_phash,
)

SRC_SET = "sv3pt5"  # English "151"
NEW_SET_ID = "CS151C"
NEW_SET_NAME = "151 (Simplified Chinese)"
BASE_CARDS = 151  # 1-151 clone the English base set; 152-192 are the zh secrets
SET_TOTAL = 192
IMAGES_DIR = Path(__file__).resolve().parent.parent / "data" / "card_images"
# Cryst's Card Database (简中PTCG) hosts the actual zh prints, number-keyed.
ZH_IMAGE_URL = "https://tcg.mik.moe/static/img/151C/{n:03d}.png"
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "PokemonCardLister/1.0"})

# fields overridden on each clone; everything else (phash*, dhash*, hue_phash,
# image_url_*, hp, types, attacks, pokedex, rarity, supertype...) is copied as-is.
_PRICE_FIELDS = (
    "tcgplayer_url",
    "tcgplayer_price_market",
    "tcgplayer_price_low",
    "tcgplayer_price_mid",
    "tcgplayer_price_high",
    "tcgplayer_prices_json",
    "tcgplayer_updated_at",
)

# mik's rarity codes mapped onto the vocabulary the rest of the DB uses. The zh
# run's tiers are not a clean one-to-one with the English ones: S and AR are both
# the full-art illustration tier, and SR/SSR both land on Ultra Rare (SSR is the
# gold-bordered variant, which English 151 does not distinguish). Unknown codes
# pass through unchanged rather than being forced into the wrong bucket.
MIK_RARITY = {
    "C": "Common",
    "U": "Uncommon",
    "R": "Rare",
    "RR": "Double Rare",
    "S": "Illustration Rare",
    "AR": "Illustration Rare",
    "SR": "Ultra Rare",
    "SSR": "Ultra Rare",
    "SAR": "Special Illustration Rare",
    "UR": "Hyper Rare",
}

# yorenCode carries the national Pokédex number for most secrets ("P077",
# "P0063"); the ex cards carry an internal "Y1181" instead and resolve by name.
_YOREN_DEX = re.compile(r"^P0*(\d+)$")


def _zh_name(dex: int) -> str | None:
    try:
        r = SESSION.get(f"https://pokeapi.co/api/v2/pokemon-species/{dex}/", timeout=20)
        r.raise_for_status()
        for n in r.json().get("names", []):
            if n["language"]["name"] == "zh-hans":
                return n["name"]
    except Exception:
        return None
    return None


def seed_base_cards(conn: sqlite3.Connection, *, dry_run: bool = False) -> int:
    """Clone English 151 #1-151 into CS151C rows with Simplified-Chinese names."""
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(cards)")]
    rows = conn.execute(
        "SELECT * FROM cards WHERE set_id=? AND number GLOB '[0-9]*' "
        "AND CAST(number AS INTEGER) BETWEEN 1 AND ? ORDER BY CAST(number AS INTEGER)",
        (SRC_SET, BASE_CARDS),
    ).fetchall()
    print(f"[src] {len(rows)} English 151 base cards")

    # fetch Simplified-Chinese names concurrently (dex number == card number)
    dexes = [int(r["number"]) for r in rows]
    with ThreadPoolExecutor(max_workers=10) as ex:
        zh_names = dict(zip(dexes, ex.map(_zh_name, dexes), strict=True))
    got = sum(1 for v in zh_names.values() if v)
    print(f"[names] {got}/{len(dexes)} Simplified-Chinese names from PokeAPI")

    inserted = 0
    for r in rows:
        n = int(r["number"])
        rec = {c: r[c] for c in cols}
        rec["id"] = f"ch-{NEW_SET_ID}-{n:03d}"
        rec["set_id"] = NEW_SET_ID
        rec["set_name"] = NEW_SET_NAME
        rec["set_series"] = "Scarlet & Violet"
        rec["set_printed_total"] = BASE_CARDS
        rec["set_total"] = SET_TOTAL
        rec["number"] = f"{n}/{BASE_CARDS}"
        rec["name_en"] = r["name"]
        rec["name"] = zh_names.get(n) or r["name"]
        rec["language"] = "ch"
        rec["variant"] = None
        rec["image_url_small"] = ZH_IMAGE_URL.format(n=n)
        rec["image_url_large"] = ZH_IMAGE_URL.format(n=n)
        for f in _PRICE_FIELDS:
            rec[f] = None
        if dry_run:
            if n in (1, 109, 133, 151):
                print(f"  would add {rec['id']}: {rec['name']} ({rec['name_en']}) {rec['number']}")
            inserted += 1
            continue
        placeholders = ",".join("?" for _ in cols)
        conn.execute(
            f"INSERT OR REPLACE INTO cards ({','.join(cols)}) VALUES ({placeholders})",
            [rec[c] for c in cols],
        )
        inserted += 1

    if not dry_run:
        conn.commit()
    print(f"[base] {inserted} CS151C rows {'would be ' if dry_run else ''}added")
    return inserted


def resolve_dex(entry: mik.MikCard, zh_name_to_dex: dict[str, int]) -> int | None:
    """The national Pokédex number a secret rare depicts.

    yorenCode answers directly for the 22 cards that carry a "P" code (the four
    Pikachu illustration rares among them). The ex cards carry an internal code
    instead, so they resolve by stripping the trailing "ex" from the zh name and
    looking it up among the base rows — which is why this runs after them.
    """
    match = _YOREN_DEX.match(entry.yoren_code or "")
    if match:
        return int(match.group(1))
    return zh_name_to_dex.get(re.sub(r"ex$", "", entry.name_zh).strip())


def _secret_row(base: sqlite3.Row, cols: list[str], entry: mik.MikCard, number: int, image: Image.Image) -> dict:
    """Build one secret-rare row: the base card's data, this card's own art."""
    is_ex = "ex" in entry.subtypes or entry.name_zh.endswith("ex")
    url = mik.image_url(NEW_SET_ID, entry.card_index)
    phash, phash_r, phash_g, phash_b = compute_artwork_phash(image)
    dhash, dhash_r, dhash_g, dhash_b = compute_artwork_dhash(image)

    rec = {c: base[c] for c in cols}
    rec["id"] = f"ch-{NEW_SET_ID}-{number:03d}"
    rec["number"] = f"{number}/{BASE_CARDS}"
    rec["name"] = entry.name_zh
    rec["name_en"] = f"{base['name_en']} ex" if is_ex and not base["name_en"].endswith(" ex") else base["name_en"]
    rec["rarity"] = MIK_RARITY.get(entry.rarity or "", entry.rarity)
    rec["subtypes"] = json.dumps(list(entry.subtypes))
    rec["image_url_small"] = url
    rec["image_url_large"] = url
    rec["phash"], rec["phash_r"], rec["phash_g"], rec["phash_b"] = phash, phash_r, phash_g, phash_b
    rec["dhash"], rec["dhash_r"], rec["dhash_g"], rec["dhash_b"] = dhash, dhash_r, dhash_g, dhash_b
    rec["hue_phash"] = compute_artwork_hue_phash(image)
    rec["set_symbol_phash"] = None
    rec["variant"] = None
    for f in _PRICE_FIELDS:
        rec[f] = None
    return rec


def seed_secret_rares(conn: sqlite3.Connection, images_dir: Path, *, dry_run: bool = False) -> int:
    """Add CS151C 152-192 from the mik roster, hashed from their own artwork.

    Rows that already carry a phash are left alone, so a rebuild neither
    re-downloads 41 images nor overwrites a repair.
    """
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(cards)")]
    base_rows = {
        int(r["id"].rsplit("-", 1)[1]): r
        for r in conn.execute("SELECT * FROM cards WHERE set_id = ? ORDER BY id", (NEW_SET_ID,))
        if int(r["id"].rsplit("-", 1)[1]) <= BASE_CARDS
    }
    if not base_rows:
        print("[secrets] no CS151C base rows yet — run the base pass first")
        return 0
    zh_name_to_dex = {row["name"]: dex for dex, row in base_rows.items()}

    roster = mik.fetch_roster(NEW_SET_ID)
    secrets = [entry for entry in roster if int(entry.card_index) > BASE_CARDS]
    print(f"[secrets] {len(secrets)} roster entries above #{BASE_CARDS}")

    written = 0
    for entry in secrets:
        number = int(entry.card_index)
        card_id = f"ch-{NEW_SET_ID}-{number:03d}"
        existing = conn.execute("SELECT phash FROM cards WHERE id = ?", (card_id,)).fetchone()
        if existing is not None and existing["phash"]:
            continue

        dex = resolve_dex(entry, zh_name_to_dex)
        base = base_rows.get(dex) if dex else None
        if base is None:
            print(f"  UNRESOLVED {card_id}: {entry.name_zh} (yorenCode {entry.yoren_code})")
            continue

        url = mik.image_url(NEW_SET_ID, entry.card_index)
        print(f"  {card_id}: {entry.name_zh} [{entry.rarity}] <- dex {dex} ({base['name_en']})")
        if dry_run:
            written += 1
            continue

        resp = SESSION.get(url, timeout=30)
        resp.raise_for_status()
        image = Image.open(BytesIO(resp.content)).convert("RGB")
        rec = _secret_row(base, cols, entry, number, image)
        images_dir.mkdir(parents=True, exist_ok=True)
        image.save(images_dir / f"{card_id}.png")
        placeholders = ",".join("?" for _ in cols)
        conn.execute(
            f"INSERT OR REPLACE INTO cards ({','.join(cols)}) VALUES ({placeholders})",
            [rec[c] for c in cols],
        )
        written += 1

    if not dry_run:
        conn.commit()
    print(f"[secrets] {written} rows {'would be ' if dry_run else ''}written")
    return written


def seed_chinese_151(conn: sqlite3.Connection, images_dir: Path = IMAGES_DIR, *, dry_run: bool = False) -> None:
    """Seed the whole CS151C set: the 1-151 clone, then the 152-192 secrets.

    set_printed_total stays 151 because that is what the cards print and what
    OCR set-verification compares against; only set_total counts the secrets.
    """
    seed_base_cards(conn, dry_run=dry_run)
    seed_secret_rares(conn, images_dir, dry_run=dry_run)
    if not dry_run:
        conn.execute("UPDATE cards SET set_total = ? WHERE set_id = ?", (SET_TOTAL, NEW_SET_ID))
        conn.commit()


def verify(conn: sqlite3.Connection) -> int:
    """Check every secret rare against the English card its artwork matches.

    The zh secrets reuse the English run's illustrations, so the nearest English
    card by artwork phash says which Pokémon each stored image actually shows.
    Agreement with the species we cloned from is the check that the by-species
    mapping did not slip.
    """
    english = conn.execute(
        "SELECT id, name, set_name, number, phash, national_pokedex_numbers FROM cards "
        "WHERE game = 'pokemon' AND language = 'en' AND phash IS NOT NULL "
        "AND national_pokedex_numbers IS NOT NULL AND national_pokedex_numbers != '[]'"
    ).fetchall()
    en_bits = np.array([imagehash.hex_to_hash(r["phash"]).hash.flatten() for r in english])
    print(f"cross-checking against {len(english)} hashed English cards")

    rows = [
        r
        for r in conn.execute(
            "SELECT id, number, name, name_en, phash, national_pokedex_numbers FROM cards "
            "WHERE set_id = ? AND phash IS NOT NULL ORDER BY id",
            (NEW_SET_ID,),
        )
        if int(r["id"].rsplit("-", 1)[1]) > BASE_CARDS
    ]

    agree = disagree = 0
    for row in rows:
        dexes = set(json.loads(row["national_pokedex_numbers"] or "[]"))
        q = imagehash.hex_to_hash(row["phash"]).hash.flatten()
        distances = (en_bits != q).sum(axis=1)
        i = int(distances.argmin())
        best = english[i]
        distance = int(distances[i])
        best_dexes = set(json.loads(best["national_pokedex_numbers"] or "[]"))
        if distance <= 16 and dexes & best_dexes:
            agree += 1
        else:
            disagree += 1
            print(
                f"  {row['id']} (#{row['number']}) {row['name_en']!r} dex={sorted(dexes)} "
                f"nearest={best['name']!r} [{best['set_name']} #{best['number']}] "
                f"dex={sorted(best_dexes)} d={distance}"
            )
    print(f"[verify] agree={agree} disagree={disagree} of {len(rows)} secret rares")
    return 1 if disagree else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verify", action="store_true", help="cross-check secret rares against the English artwork")
    args = ap.parse_args()
    if args.dry_run:
        print("=== DRY RUN (no writes) ===")

    conn = get_connection()
    try:
        if args.verify:
            return verify(conn)
        seed_chinese_151(conn, IMAGES_DIR, dry_run=args.dry_run)
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
