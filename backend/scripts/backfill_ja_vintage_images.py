#!/usr/bin/env python3
"""Backfill card images + artwork hashes for the pre-2007 Japanese sets in cards.db.

`build_card_db.py` sources every Japanese card from TCGdex and derives the image
URLs from the card's `image` field (`insert_cards_ja`: `f"{image_base}/low.png"`).
TCGdex *has* the metadata for the vintage Japanese sets — `GET /v2/ja/sets/neo1`
returns all 96 cards — but those card records carry no `image` key at all, so
`image_base` is None and both image columns land NULL. No image means no phash,
and a row with no phash can never be matched by a scan. That is the population
repaired here: 26 sets, 100% imageless, PMCG1 (1996) through PCG9 (2006), plus
VS1 and web1, which never had an English release at all.

Ground truth is TCG Collector's Japanese catalog. Its set pages label every card
with its **catalog collector number** ("No. 014") and its English name in the same
DOM node as the image, so the join is by number, never by gallery position —
positional pairing is what corrupted the Chinese Gem Pack sets in this repo (see
fetch_gem_packs.py). A number with no image at the source is skipped rather than
filled from a neighbour.

scripts/assets/ja_vintage_image_map.json holds that scrape: set_id -> number ->
{url, name, title}. The pages sit behind a bot filter and were read once through
a real browser; the images live on static.tcgcollector.com, which serves them to
a plain client, so this script itself needs no browser.

Three checks were run before trusting the mapping:

1.  Every entry's own label agrees with its key — the "No. NNN" inside each
    card's title matches the number the image was filed under. Enforced on every
    run in `load_map`; a mismatch aborts rather than writes.

2.  Pre-2007 Japanese cards print no collector number on the face, so numbering
    cannot be read off the card. But the vintage Japanese and English printings
    share the same illustration, and this database already holds 23,600 hashed
    English cards, so for each fetched image the nearest English card by artwork
    phash says what the image actually depicts. Across the 24 sets with an
    English counterpart that nearest card lands in the matching English set and
    carries the name TCG Collector filed the image under. `--verify` reruns it.

3.  VS1 and web1 have no English printing, so the phash cross-check cannot
    adjudicate them. They were checked instead against Bulbagarden Archives,
    which hosts these two Japan-only sets as individually numbered scans
    (`FalknerPidgeotVS1.jpg`, `IvysaurPokémonWeb1.jpg`); `--verify-jp-only`
    refetches those and compares them by phash to what we stored.

Idempotent: rows that already carry a phash are skipped, and a previously
downloaded data/card_images/<card_id>.png is reused instead of refetched.
Writes commit in small batches and retry on `database is locked`, so it is safe
to run against a database another process is also writing.

Usage:
    python -m scripts.backfill_ja_vintage_images --dry-run
    python -m scripts.backfill_ja_vintage_images --backup /tmp/ja_vintage_backup.json
    python -m scripts.backfill_ja_vintage_images --sets neo1,neo2
    python -m scripts.backfill_ja_vintage_images --verify
    python -m scripts.backfill_ja_vintage_images --verify-jp-only
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import sqlite3
import sys
import time
from io import BytesIO
from pathlib import Path

import imagehash
import numpy as np
import requests
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.db.database import get_connection
from scripts.cardbuild.image_hash import (
    compute_artwork_dhash,
    compute_artwork_hue_phash,
    compute_artwork_phash,
)

BACKEND_DIR = Path(__file__).resolve().parent.parent
IMAGE_DIR = BACKEND_DIR / "data" / "card_images"
MAP_PATH = Path(__file__).resolve().parent / "assets" / "ja_vintage_image_map.json"

SESSION = requests.Session()
SESSION.headers.update(
    {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        )
    }
)
REQUEST_DELAY = 0.25
MAX_RETRIES = 5
COMMIT_EVERY = 50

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
    "image_url_small",
    "image_url_large",
)

# The two Japan-only sets, and how Bulbagarden Archives names their scans.
BULBA_API = "https://archives.bulbagarden.net/w/api.php"
BULBA_CATEGORIES = {
    "VS1": ("Pokémon VS", re.compile(r"^File:(.+?)VS(\d+)\.(?:jpg|png)$")),
    "web1": ("Pokémon Web", re.compile(r"^File:(.+?)Pokémon\s*Web(\d+)\.(?:jpg|png)$", re.IGNORECASE)),
}

# Each title ends in the card's own number, either "(... No. 014)" for the sets
# whose cards print none, or "(... 001/141)" for VS1, whose cards do.
_TITLE_NUMBER = re.compile(r"No\.\s*(\d+)\s*\)\s*$|(\d+)\s*/\s*\d+\s*\)\s*$")


class Missing(Exception):
    """The source has no image at this collector number."""


def as_number(raw: str | None) -> int | None:
    """Collector number as an int. '014' and '001/141' are cards 14 and 1."""
    if not raw:
        return None
    head = raw.split("/")[0].strip()
    return int(head) if head.isdigit() else None


def load_map() -> dict[str, dict[int, dict]]:
    """Read the scraped catalog, asserting each entry is filed under its own number."""
    raw = json.loads(MAP_PATH.read_text())
    out: dict[str, dict[int, dict]] = {}
    for set_id, entries in raw.items():
        by_number: dict[int, dict] = {}
        for key, entry in entries.items():
            number = as_number(key)
            if number is None:
                continue
            m = _TITLE_NUMBER.search(entry.get("title") or "")
            labelled = int(m.group(1) or m.group(2)) if m else None
            if labelled is None or labelled != number:
                raise SystemExit(
                    f"{set_id}: entry filed under #{number} is labelled {labelled} "
                    f"({entry.get('title')!r}) — refusing to use a misaligned map"
                )
            by_number[number] = entry
        out[set_id] = by_number
    return out


def fetch_image(url: str) -> Image.Image:
    """GET one card image, backing off through transient failures. 404 -> Missing."""
    last: Exception | None = None
    for attempt in range(MAX_RETRIES):
        try:
            resp = SESSION.get(url, timeout=45)
            if resp.status_code == 404:
                raise Missing(url)
            resp.raise_for_status()
            return Image.open(BytesIO(resp.content)).convert("RGB")
        except Missing:
            raise
        except Exception as exc:
            last = exc
            wait = min(2 ** (attempt + 1), 60)
            print(f"      {type(exc).__name__}, retrying in {wait}s")
            time.sleep(wait)
    raise RuntimeError(f"gave up on {url}: {last}")


def load_image(card_id: str, url: str) -> Image.Image:
    """Return the cached PNG if we already downloaded it, otherwise fetch and cache."""
    cached = IMAGE_DIR / f"{card_id.replace('/', '_')}.png"
    if cached.exists() and cached.stat().st_size > 0:
        try:
            return Image.open(cached).convert("RGB")
        except Exception:
            cached.unlink(missing_ok=True)
    image = fetch_image(url)
    time.sleep(REQUEST_DELAY)
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    image.save(cached)
    return image


def commit_with_retry(conn: sqlite3.Connection) -> None:
    """Commit, waiting out a concurrent writer rather than losing the batch."""
    for attempt in range(6):
        try:
            conn.commit()
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                raise
            wait = 2**attempt
            print(f"  database is locked, retrying commit in {wait}s")
            time.sleep(wait)
    conn.commit()


def target_rows(conn: sqlite3.Connection, set_id: str) -> list[sqlite3.Row]:
    """Imageless / unhashed ja rows for one set, lowest number first."""
    return conn.execute(
        "SELECT id, number, name, name_en FROM cards "
        "WHERE game = 'pokemon' AND language = 'ja' AND set_id = ? AND phash IS NULL "
        "ORDER BY CAST(number AS INTEGER)",
        (set_id,),
    ).fetchall()


def write_backup(conn: sqlite3.Connection, set_ids: list[str], path: Path) -> int:
    """Snapshot every row this run could touch, so the write can be undone."""
    payload = []
    for set_id in set_ids:
        rows = conn.execute(
            "SELECT id, number, name, name_en, set_id, image_url_small, image_url_large, "
            "phash, phash_r, phash_g, phash_b, dhash, dhash_r, dhash_g, dhash_b, hue_phash "
            "FROM cards WHERE game = 'pokemon' AND language = 'ja' AND set_id = ? AND phash IS NULL",
            (set_id,),
        ).fetchall()
        payload.extend(dict(r) for r in rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1, ensure_ascii=False))
    return len(payload)


def backfill(
    conn: sqlite3.Connection,
    catalog: dict[str, dict[int, dict]],
    set_ids: list[str],
    dry_run: bool,
) -> dict[str, dict[str, int]]:
    stats: dict[str, dict[str, int]] = {}
    for set_id in set_ids:
        by_number = catalog.get(set_id, {})
        rows = target_rows(conn, set_id)
        done = missing = failed = dup = 0
        seen_phash: dict[str, str] = {}
        print(f"\n[{set_id}] {len(rows)} rows to fill from {len(by_number)} catalog entries")
        for i, row in enumerate(rows, 1):
            number = as_number(row["number"])
            entry = by_number.get(number) if number is not None else None
            if entry is None:
                print(f"  {row['id']} (#{row['number']}): not in the source catalog")
                missing += 1
                continue
            if dry_run:
                done += 1
                continue
            try:
                image = load_image(row["id"], entry["url"])
            except Missing:
                print(f"  {row['id']} (#{row['number']}): source image gone")
                missing += 1
                continue
            except Exception as exc:
                print(f"  {row['id']} (#{row['number']}): {exc}")
                failed += 1
                continue

            phash, phash_r, phash_g, phash_b = compute_artwork_phash(image)
            dhash, dhash_r, dhash_g, dhash_b = compute_artwork_dhash(image)
            hue_phash = compute_artwork_hue_phash(image)

            # A source that silently served a placeholder would hand every row the
            # same artwork; refuse the duplicate rather than seed the matcher with
            # a set full of identical hashes.
            if phash in seen_phash:
                print(f"  {row['id']} (#{row['number']}): artwork duplicates {seen_phash[phash]}, skipping")
                dup += 1
                continue
            seen_phash[phash] = row["id"]

            # The id already comes from a language='ja' SELECT and is the primary
            # key, but the language guard is repeated on the write so no future
            # edit to the row query can widen what this statement can reach.
            conn.execute(
                f"UPDATE cards SET {', '.join(f'{c} = ?' for c in HASH_COLUMNS)} WHERE id = ? AND language = 'ja'",
                (
                    phash,
                    phash_r,
                    phash_g,
                    phash_b,
                    dhash,
                    dhash_r,
                    dhash_g,
                    dhash_b,
                    hue_phash,
                    entry["url"],
                    entry["url"],
                    row["id"],
                ),
            )
            done += 1
            if done % COMMIT_EVERY == 0:
                commit_with_retry(conn)
                print(f"  ...{i}/{len(rows)} ({done} written)")
        if not dry_run:
            commit_with_retry(conn)
        stats[set_id] = {"rows": len(rows), "written": done, "missing": missing, "failed": failed, "duplicate": dup}
        print(f"[{set_id}] written={done} missing={missing} failed={failed} duplicate={dup}")
    return stats


def _norm(text: str | None) -> str:
    return (text or "").lower().replace("é", "e").replace("'", "'").replace(" ", "")


def verify(conn: sqlite3.Connection, catalog: dict[str, dict[int, dict]], set_ids: list[str]) -> None:
    """Cross-check stored artwork against the English printing of the same card.

    Vintage Japanese and English cards share the illustration, so the nearest
    English card by artwork phash says what each stored image actually depicts.
    Agreement with the name the source filed that number under is the check.
    """
    english = conn.execute(
        "SELECT name, set_name, number, phash FROM cards "
        "WHERE game = 'pokemon' AND language = 'en' AND phash IS NOT NULL"
    ).fetchall()
    en_bits = np.array([imagehash.hex_to_hash(r["phash"]).hash.flatten() for r in english])
    print(f"cross-checking against {len(english)} hashed English cards")

    for set_id in set_ids:
        by_number = catalog.get(set_id, {})
        rows = conn.execute(
            "SELECT id, number, name_en, phash FROM cards "
            "WHERE game = 'pokemon' AND language = 'ja' AND set_id = ? AND phash IS NOT NULL "
            "ORDER BY CAST(number AS INTEGER)",
            (set_id,),
        ).fetchall()
        agree = disagree = unnamed = 0
        nearest_sets: collections.Counter[str] = collections.Counter()
        for row in rows:
            entry = by_number.get(as_number(row["number"])) or {}
            source_name = entry.get("name") or ""
            q = imagehash.hex_to_hash(row["phash"]).hash.flatten()
            distances = (en_bits != q).sum(axis=1)
            i = int(distances.argmin())
            distance = int(distances[i])
            best = english[i]
            nearest_sets[best["set_name"] if distance <= 16 else "(no English twin)"] += 1
            if not source_name:
                unnamed += 1
                continue
            if distance <= 16 and _norm(source_name) in _norm(best["name"]):
                agree += 1
            else:
                disagree += 1
                print(
                    f"  {row['id']} (#{row['number']}) source={source_name!r} "
                    f"nearest={best['name']!r} [{best['set_name']} #{best['number']}] d={distance}"
                )
        print(
            f"[{set_id}] agree={agree} disagree={disagree} unnamed={unnamed} of {len(rows)}"
            f" | nearest English sets: {nearest_sets.most_common(3)}"
        )


def verify_jp_only(conn: sqlite3.Connection) -> None:
    """Check VS1 / web1 against Bulbagarden Archives' independently numbered scans.

    These two sets never had an English printing, so `verify`'s English-artwork
    cross-check cannot adjudicate them. Bulbagarden files each card under its own
    number in the filename, which makes it a second opinion on the numbering.
    """
    api = requests.Session()
    api.headers.update({"User-Agent": "PokemonCardLister/1.0 (card-db verification)"})
    for set_id, (category, pattern) in BULBA_CATEGORIES.items():
        titles: list[str] = []
        params = {
            "action": "query",
            "format": "json",
            "list": "categorymembers",
            "cmtitle": "Category:" + category,
            "cmlimit": "500",
            "cmtype": "file",
        }
        while True:
            data = api.get(BULBA_API, params=params, timeout=45).json()
            titles += [m["title"] for m in data["query"]["categorymembers"]]
            if "continue" not in data:
                break
            params.update(data["continue"])

        by_number: dict[int, str] = {}
        for title in titles:
            m = pattern.match(title)
            if m:
                by_number.setdefault(int(m.group(2)), title)
        print(f"[{set_id}] {len(by_number)} numbered scans in Bulbagarden '{category}'")

        rows = conn.execute(
            "SELECT id, number, phash FROM cards "
            "WHERE game = 'pokemon' AND language = 'ja' AND set_id = ? AND phash IS NOT NULL "
            "ORDER BY CAST(number AS INTEGER)",
            (set_id,),
        ).fetchall()
        agree = disagree = absent = 0
        for row in rows:
            title = by_number.get(as_number(row["number"]))
            if not title:
                absent += 1
                continue
            info = api.get(
                BULBA_API,
                params={"action": "query", "format": "json", "prop": "imageinfo", "iiprop": "url", "titles": title},
                timeout=45,
            ).json()
            page = next(iter(info["query"]["pages"].values()))
            image = Image.open(BytesIO(api.get(page["imageinfo"][0]["url"], timeout=60).content)).convert("RGB")
            distance = imagehash.hex_to_hash(compute_artwork_phash(image)[0]) - imagehash.hex_to_hash(row["phash"])
            if distance <= 16:
                agree += 1
            else:
                disagree += 1
                print(f"  {row['id']} (#{row['number']}) vs {title}: phash distance {distance}")
            time.sleep(REQUEST_DELAY)
        print(f"[{set_id}] agree={agree} disagree={disagree} not_on_bulbagarden={absent} of {len(rows)}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="report what would change, write nothing")
    ap.add_argument("--sets", help="comma-separated subset of the mapped sets")
    ap.add_argument("--backup", type=Path, help="write a JSON snapshot of the target rows here first")
    ap.add_argument("--verify", action="store_true", help="cross-check stored artwork against the English printings")
    ap.add_argument("--verify-jp-only", action="store_true", help="cross-check VS1/web1 against Bulbagarden scans")
    args = ap.parse_args()

    catalog = load_map()
    set_ids = list(catalog)
    if args.sets:
        set_ids = [s.strip() for s in args.sets.split(",") if s.strip()]
        unknown = [s for s in set_ids if s not in catalog]
        if unknown:
            print(f"unmapped set(s): {', '.join(unknown)}")
            return 2

    conn = get_connection()
    try:
        if args.verify_jp_only:
            verify_jp_only(conn)
            return 0
        if args.verify:
            verify(conn, catalog, set_ids)
            return 0

        if args.dry_run:
            print("=== DRY RUN (no writes) ===")
        if args.backup and not args.dry_run:
            n = write_backup(conn, set_ids, args.backup)
            print(f"backed up {n} rows to {args.backup}")

        stats = backfill(conn, catalog, set_ids, args.dry_run)
    finally:
        conn.close()

    total = sum(s["written"] for s in stats.values())
    missing = sum(s["missing"] for s in stats.values())
    failed = sum(s["failed"] for s in stats.values())
    dup = sum(s["duplicate"] for s in stats.values())
    verb = "would fill" if args.dry_run else "filled"
    print(f"\n{verb} {total} rows; {missing} absent at source, {failed} failed, {dup} duplicate-artwork")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
