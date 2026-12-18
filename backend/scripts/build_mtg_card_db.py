#!/usr/bin/env python3
"""
Build the Magic: The Gathering slice of the card database from Scryfall bulk data.

This is additive to the Pokemon pipeline (build_card_db.py) — it only ever
touches rows with game='mtg'. Pokemon rows are never read or modified.

Pipeline:
  1. Fetch the Scryfall bulk-data manifest, resolve the ``all_cards`` download
     URI (the only bulk file that contains non-English printings).
  2. STREAM the (2.5 GB) JSON array object-by-object — never load it whole. An
     ``ijson`` fast-path is used when installed; otherwise a small hand-rolled
     incremental array parser handles it.
  3. Keep only paper cards (``'paper' in games``), optionally filtered by
     ``--sets`` / ``--langs`` / ``--limit``.
  4. Download each printing's card image from *.scryfall.io (no rate limit) and
     compute artwork phash/dhash/hue hashes with the shared cardbuild helpers.
     Transform / modal-DFC layouts index BOTH faces (a separate ``…-b`` row).
     Printings whose ``image_status`` is missing/placeholder are stored with
     NULL hashes (identification falls back to OCR + the English printing).
  5. Upsert rows keyed ``mtg-{set}-{collector}-{lang}`` (idempotent, resumable).
     Scryfall ``prices`` (usd/usd_foil/usd_etched) seed tcgplayer_prices_json.

Usage:
    python scripts/build_mtg_card_db.py --sets mid,neo --langs en,ja --limit 500
    python scripts/build_mtg_card_db.py               # full build (all paper cards)
    python scripts/build_mtg_card_db.py --skip-images  # metadata only
"""

from __future__ import annotations

import argparse
import codecs
import functools
import json
import re
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db.database import get_connection, init_db
from scripts.cardbuild.image_hash import (
    IMAGES_DIR,
    compute_artwork_dhash,
    compute_artwork_hue_phash,
    compute_artwork_phash,
)

BULK_MANIFEST_URL = "https://api.scryfall.com/bulk-data"
SETS_URL = "https://api.scryfall.com/sets"

# A real, descriptive User-Agent is required by the Scryfall API (the image
# origins on *.scryfall.io have no such requirement, but reuse it anyway).
_HEADERS = {
    "User-Agent": "PokemonCardLister-MTG/1.0 (card inventory tool)",
    "Accept": "application/json",
}

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": _HEADERS["User-Agent"]})

# Printed language code on the card → Scryfall language code.
PRINTED_LANG_TO_SCRYFALL = {
    "EN": "en",
    "SP": "es",
    "ES": "es",
    "FR": "fr",
    "DE": "de",
    "IT": "it",
    "PT": "pt",
    "JP": "ja",
    "JA": "ja",
    "KR": "ko",
    "KO": "ko",
    "RU": "ru",
    "CS": "zhs",
    "CT": "zht",
    "PH": "ph",
}

# Layouts whose faces carry their own image_uris — index both faces.
_TWO_IMAGE_LAYOUTS = frozenset({"transform", "modal_dfc", "double_faced_token", "reversible_card", "art_series"})

# Layouts whose two faces are two DIFFERENT cards on one piece of cardboard, so
# the physical product is named "Front // Back". art_series and reversible_card
# are excluded because both their faces carry the same name; double_faced_token
# is excluded because mtg_token_pairs owns its pair metadata (from TCGCSV).
_COMBINED_NAME_LAYOUTS = frozenset({"transform", "modal_dfc"})

# image_status values that mean "no real scan of this printing exists".
_BAD_IMAGE_STATUS = frozenset({"missing", "placeholder"})


# ---------------------------------------------------------------------------
# Streaming JSON-array parser (no full-file load)
# ---------------------------------------------------------------------------


def _stream_objects_manual(byte_iter):
    """Yield each top-level object from a streamed JSON array of objects.

    Tracks brace depth and string/escape state so nested objects and escaped
    quotes inside strings never split an object early. Handles UTF-8 sequences
    split across byte chunks via an incremental decoder.
    """
    decoder = codecs.getincrementaldecoder("utf-8")()
    depth = 0
    in_string = False
    escape = False
    started = False
    buf: list[str] = []

    for chunk in byte_iter:
        text = decoder.decode(chunk)
        for ch in text:
            if not started:
                if ch == "[":
                    started = True
                continue
            if depth == 0:
                if ch == "{":
                    depth = 1
                    buf = ["{"]
                    in_string = False
                    escape = False
                elif ch == "]":
                    return
                continue
            buf.append(ch)
            if in_string:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_string = False
            elif ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    yield json.loads("".join(buf))
                    buf = []


def stream_bulk_cards(download_uri: str, *, local_file: str | None = None):
    """Yield Scryfall card objects from a bulk file, streaming (never whole)."""
    if local_file:
        # Local file may be a plain JSON array on disk.
        try:
            import ijson  # type: ignore

            with open(local_file, "rb") as f:
                yield from ijson.items(f, "item")
            return
        except ImportError:
            pass
        with open(local_file, "rb") as f:
            yield from _stream_objects_manual(iter(lambda: f.read(1 << 20), b""))
        return

    resp = SESSION.get(download_uri, stream=True, timeout=120)
    resp.raise_for_status()
    try:
        import ijson  # type: ignore

        # ijson can parse directly off the (decoded) raw stream.
        resp.raw.decode_content = True
        yield from ijson.items(resp.raw, "item")
    except ImportError:
        yield from _stream_objects_manual(resp.iter_content(chunk_size=1 << 20))
    finally:
        resp.close()


def resolve_all_cards_entry() -> dict:
    """Return the Scryfall manifest entry for the ``all_cards`` bulk file."""
    resp = SESSION.get(BULK_MANIFEST_URL, headers=_HEADERS, timeout=30)
    resp.raise_for_status()
    for entry in resp.json()["data"]:
        if entry.get("type") == "all_cards":
            return entry
    raise RuntimeError("Scryfall manifest has no 'all_cards' bulk entry")


def resolve_all_cards_uri() -> str:
    return resolve_all_cards_entry()["download_uri"]


def download_bulk_to_disk(
    download_uri: str,
    dest_dir: Path,
    *,
    expected_size: int | None = None,
    max_retries: int = 8,
) -> Path:
    """Download the (2.5 GB) bulk file to disk, resumable across network drops.

    Streaming-and-parsing off one long HTTP connection is fragile: a single
    ``IncompleteRead`` mid-download kills the whole build with no progress
    saved. Instead we fetch to a local cache file first — resuming via HTTP
    Range on any connection break — then the caller streams from the file
    (a disk read never breaks mid-array). The cache is keyed by the bulk
    file's dated basename, so a new day's manifest lands in a fresh file
    and a stale partial is never appended to a different day's bytes.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = download_uri.rstrip("/").split("/")[-1] or "scryfall_all_cards.json"
    dest = dest_dir / name

    if expected_size and dest.exists() and dest.stat().st_size == expected_size:
        print(f"  cached bulk file already complete: {dest} ({expected_size:,} bytes)")
        return dest
    # A partial larger than expected is corrupt/stale — start clean.
    if expected_size and dest.exists() and dest.stat().st_size > expected_size:
        dest.unlink()

    attempt = 0
    while True:
        have = dest.stat().st_size if dest.exists() else 0
        if expected_size and have == expected_size:
            break
        headers = dict(_HEADERS)
        mode = "ab" if have else "wb"
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            with SESSION.get(download_uri, headers=headers, stream=True, timeout=120) as resp:
                # 200 => server ignored our Range; restart from scratch.
                if have and resp.status_code == 200:
                    have, mode = 0, "wb"
                resp.raise_for_status()
                with open(dest, mode) as f:
                    for chunk in resp.iter_content(chunk_size=1 << 20):
                        if chunk:
                            f.write(chunk)
            got = dest.stat().st_size
            if not expected_size or got >= expected_size:
                print(f"  downloaded bulk file: {dest} ({got:,} bytes)")
                return dest
            # Short read without an exception — loop to resume the remainder.
            attempt += 1
            print(f"  short read ({got:,}/{expected_size:,}); resuming...")
        except (requests.RequestException, OSError) as exc:
            attempt += 1
            if attempt > max_retries:
                raise
            got = dest.stat().st_size if dest.exists() else 0
            wait = min(30, 2**attempt)
            print(f"  download interrupted at {got:,} bytes ({exc}); retry {attempt}/{max_retries} in {wait}s...")
            time.sleep(wait)
        if attempt > max_retries:
            raise RuntimeError(f"Bulk download did not complete after {max_retries} retries: {dest}")

    return dest


# ---------------------------------------------------------------------------
# Card object → DB row(s)
# ---------------------------------------------------------------------------


@functools.lru_cache(maxsize=1)
def printed_sizes() -> dict[str, int]:
    """Set code → the denominator its cards print, where Scryfall records one.

    A card object carries no set size, and the card count is not the printed
    denominator: Time Spiral Remastered holds 411 cards but prints ``/289``,
    because its timeshifted sheet is numbered past the end of the set. Scryfall
    exposes the printed denominator on the set object as ``printed_size``, and
    only where it differs from the card count — so an absent value means "same
    as the count", which the matcher derives for itself.
    """
    try:
        resp = SESSION.get(SETS_URL, headers=_HEADERS, timeout=30)
        resp.raise_for_status()
        data = resp.json().get("data") or []
    except (requests.RequestException, ValueError) as e:
        print(f"  ! could not fetch set list ({e}); printed totals left unset")
        return {}
    return {s["code"].lower(): s["printed_size"] for s in data if s.get("code") and s.get("printed_size")}


def _safe_collector(collector_number: str) -> str:
    """URL/id-safe form of a collector number (keeps digits, letters, hyphen).

    Non-alnum runs become '_' but are NOT stripped, so a star-suffixed foil
    printing ("1★" → "1_") stays distinct from its plain sibling ("1").
    """
    safe = re.sub(r"[^A-Za-z0-9-]+", "_", collector_number)
    return safe or "x"


def _best_image_url(uris: dict | None) -> str | None:
    if not uris:
        return None
    for key in ("large", "border_crop", "normal", "png"):
        if uris.get(key):
            return uris[key]
    return None


def _prices_payload(card: dict) -> tuple[dict | None, float | None]:
    """Build the tcgplayer_prices_json dict and a headline market price.

    Maps Scryfall prices → the finish subtypes CardPrices understands:
      usd → 'Non-Foil', usd_foil → 'Foil', usd_etched → 'Etched'.
    """
    prices = card.get("prices") or {}
    tcg_id = card.get("tcgplayer_id")
    tcg_etched_id = card.get("tcgplayer_etched_id")

    def _to_float(v):
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    usd = _to_float(prices.get("usd"))
    usd_foil = _to_float(prices.get("usd_foil"))
    usd_etched = _to_float(prices.get("usd_etched"))

    subtypes: dict[str, dict] = {}
    if usd is not None:
        subtypes["Non-Foil"] = {"market": usd, "low": usd, "mid": usd, "high": usd, "product_id": tcg_id}
    if usd_foil is not None:
        subtypes["Foil"] = {
            "market": usd_foil,
            "low": usd_foil,
            "mid": usd_foil,
            "high": usd_foil,
            "product_id": tcg_id,
        }
    if usd_etched is not None:
        subtypes["Etched"] = {
            "market": usd_etched,
            "low": usd_etched,
            "mid": usd_etched,
            "high": usd_etched,
            "product_id": tcg_etched_id,
        }

    headline = usd if usd is not None else (usd_foil if usd_foil is not None else usd_etched)
    return (subtypes or None), headline


def build_rows(card: dict) -> list[dict]:
    """Turn one Scryfall paper printing into 1-2 DB rows (front + optional back)."""
    set_code = card.get("set") or ""
    collector = str(card.get("collector_number") or "")
    lang = card.get("lang") or "en"
    if not set_code or not collector:
        return []

    safe = _safe_collector(collector)
    base_id = f"mtg-{set_code}-{safe}-{lang}"

    name_en = card.get("name") or ""
    printed_name = card.get("printed_name") or name_en
    image_status = card.get("image_status") or "highres_scan"
    bad_image = image_status in _BAD_IMAGE_STATUS
    prices_json, headline = _prices_payload(card)
    finishes = card.get("finishes") or []
    promo_types = card.get("promo_types") or []
    released_at = card.get("released_at")
    set_name = card.get("set_name") or set_code
    set_type = card.get("set_type")

    common = {
        "number": collector,
        "set_id": set_code,
        "set_name": set_name,
        "set_series": set_type,
        "set_release_date": released_at,
        "set_printed_total": printed_sizes().get(set_code.lower()),
        "rarity": card.get("rarity"),
        "artist": card.get("artist"),
        "flavor_text": card.get("flavor_text"),
        "language": lang,
        "game": "mtg",
        "name_en": name_en,
        "finishes_json": json.dumps(finishes) if finishes else None,
        "collector_number_raw": collector,
        "frame": card.get("frame"),
        "border_color": card.get("border_color"),
        "promo_types_json": json.dumps(promo_types) if promo_types else None,
        "layout": card.get("layout"),
        "illustration_id": card.get("illustration_id"),
        "oracle_id": card.get("oracle_id"),
        "scryfall_id": card.get("id"),
        "type_line": card.get("type_line"),
        "tcgplayer_product_id": card.get("tcgplayer_id"),
        "tcgplayer_etched_product_id": card.get("tcgplayer_etched_id"),
        "tcgplayer_prices_json": json.dumps(prices_json) if prices_json else None,
        "tcgplayer_price_market": headline,
    }

    top_image = _best_image_url(card.get("image_uris"))
    faces = card.get("card_faces") or []
    layout = card.get("layout") or ""

    if layout in _COMBINED_NAME_LAYOUTS and len(faces) == 2 and " // " in name_en:
        # Both faces are one piece of cardboard sold as "Front // Back", so both
        # rows carry that as the physical name -- a scan of either side must list
        # and title the same product. Scryfall's top-level name is the English
        # combined form on every language; the localized halves stay on `name`.
        common["physical_name"] = name_en
        common["face_names_json"] = json.dumps([f.get("name") or "" for f in faces])
        face_types = [f.get("type_line") or "" for f in faces]
        if all(face_types):
            common["face_type_lines_json"] = json.dumps(face_types)

    rows: list[dict] = []

    if top_image or not faces:
        # Single-image printing (or a face-less parent) → one row, front image.
        rows.append(
            {
                **common,
                "id": base_id,
                "name": printed_name,
                "image_url_large": top_image,
                "image_url_small": (card.get("image_uris") or {}).get("small"),
                "bad_image": bad_image,
            }
        )

    if faces and (not top_image or layout in _TWO_IMAGE_LAYOUTS):
        # Faces carry their own art (transform / modal DFC / reversible). Index
        # each face as its own row so a scan of either side matches this card.
        for idx, face in enumerate(faces):
            face_uris = face.get("image_uris")
            face_img = _best_image_url(face_uris)
            if not face_img:
                continue
            face_id = base_id if idx == 0 and not top_image else f"{base_id}-{'ab'[idx] if idx < 2 else idx}"
            face_name = face.get("printed_name") or face.get("name") or printed_name
            rows.append(
                {
                    **common,
                    "id": face_id,
                    "name": face_name,
                    "name_en": face.get("name") or name_en,
                    "type_line": face.get("type_line") or card.get("type_line"),
                    "image_url_large": face_img,
                    "image_url_small": (face_uris or {}).get("small"),
                    "bad_image": bad_image,
                }
            )

    # De-dup any accidental id collision (single-face parent already emitted).
    seen: set[str] = set()
    unique: list[dict] = []
    for r in rows:
        if r["id"] in seen:
            continue
        seen.add(r["id"])
        unique.append(r)
    return unique


# ---------------------------------------------------------------------------
# Image download + hashing
# ---------------------------------------------------------------------------


def _download(row: dict) -> tuple[str, Path | None]:
    """Download a row's image to card_images/. Returns (id, local_path|None)."""
    url = row.get("image_url_large")
    if not url or row.get("bad_image"):
        return row["id"], None
    filepath = IMAGES_DIR / f"{row['id'].replace('/', '_')}.png"
    if filepath.exists() and filepath.stat().st_size > 0:
        return row["id"], filepath
    try:
        resp = SESSION.get(url, timeout=30)
        resp.raise_for_status()
        filepath.write_bytes(resp.content)
        return row["id"], filepath
    except Exception:
        return row["id"], None


def _hash_row(row: dict, path: Path) -> None:
    """Compute and attach artwork hashes to a row from its downloaded image."""
    try:
        with Image.open(path) as im:
            image = im.convert("RGB")
        phash, phash_r, phash_g, phash_b = compute_artwork_phash(image)
        dhash, dhash_r, dhash_g, dhash_b = compute_artwork_dhash(image)
        hue = compute_artwork_hue_phash(image)
    except Exception:
        return
    row.update(
        phash=phash,
        phash_r=phash_r,
        phash_g=phash_g,
        phash_b=phash_b,
        dhash=dhash,
        dhash_r=dhash_r,
        dhash_g=dhash_g,
        dhash_b=dhash_b,
        hue_phash=hue,
    )


_UPSERT_COLUMNS = [
    "id",
    "name",
    "number",
    "set_id",
    "set_name",
    "set_series",
    "set_release_date",
    "set_printed_total",
    "rarity",
    "artist",
    "flavor_text",
    "image_url_small",
    "image_url_large",
    "phash",
    "phash_r",
    "phash_g",
    "phash_b",
    "dhash",
    "dhash_r",
    "dhash_g",
    "dhash_b",
    "hue_phash",
    "tcgplayer_prices_json",
    "tcgplayer_price_market",
    "language",
    "game",
    "name_en",
    "finishes_json",
    "collector_number_raw",
    "frame",
    "border_color",
    "promo_types_json",
    "layout",
    "illustration_id",
    "oracle_id",
    "scryfall_id",
    "type_line",
    "physical_name",
    "physical_collector_number",
    "face_names_json",
    "face_type_lines_json",
    "face_collector_numbers_json",
    "paired_card_id",
    "token_products_json",
    "tcgplayer_product_id",
    "tcgplayer_etched_product_id",
]


_FOREIGN_PRICE_BACKFILL = """
UPDATE cards SET
    tcgplayer_prices_json = (
        SELECT e.tcgplayer_prices_json FROM cards e
        WHERE e.game='mtg' AND e.language='en'
          AND e.set_id=cards.set_id
          AND e.collector_number_raw=cards.collector_number_raw
          AND e.tcgplayer_price_market IS NOT NULL LIMIT 1),
    tcgplayer_price_market = (
        SELECT e.tcgplayer_price_market FROM cards e
        WHERE e.game='mtg' AND e.language='en'
          AND e.set_id=cards.set_id
          AND e.collector_number_raw=cards.collector_number_raw
          AND e.tcgplayer_price_market IS NOT NULL LIMIT 1)
WHERE game='mtg' AND language!='en' AND tcgplayer_price_market IS NULL
  AND EXISTS (
        SELECT 1 FROM cards e
        WHERE e.game='mtg' AND e.language='en'
          AND e.set_id=cards.set_id
          AND e.collector_number_raw=cards.collector_number_raw
          AND e.tcgplayer_price_market IS NOT NULL)
"""


def backfill_foreign_prices(conn: sqlite3.Connection) -> int:
    """Give unpriced non-English printings their English sibling's price.

    Scryfall carries a USD price for the English printing only — 91% of English
    MTG rows have one against 0.3% of every other language — because TCGplayer
    is an English-language market. That left 421k foreign rows priceless, and a
    scan that landed on one showed an empty price field with no explanation.

    98.8% of them have a priced English sibling at the same set and collector
    number, and the English price is the only signal there is for what the card
    is worth, so it is what the review UI has always claimed to be showing
    ("no TCGplayer data for this language — price shown is the English
    printing's"). The product id is deliberately left alone: it points at a
    specific TCGplayer listing, and the foreign printing is not that product.
    """
    cur = conn.execute(_FOREIGN_PRICE_BACKFILL)
    conn.commit()
    return cur.rowcount


def upsert_rows(conn: sqlite3.Connection, rows: list[dict]) -> None:
    placeholders = ",".join("?" for _ in _UPSERT_COLUMNS)
    update_cols = [c for c in _UPSERT_COLUMNS if c != "id"]
    # Preserve an existing (non-null) hash if a re-run couldn't download the
    # image this time, so partial/offline re-runs never wipe good hashes.
    hash_cols = {"phash", "phash_r", "phash_g", "phash_b", "dhash", "dhash_r", "dhash_g", "dhash_b", "hue_phash"}
    set_clauses = []
    for c in update_cols:
        if c in hash_cols:
            set_clauses.append(f"{c}=COALESCE(excluded.{c}, cards.{c})")
        else:
            set_clauses.append(f"{c}=excluded.{c}")
    sql = (
        f"INSERT INTO cards ({','.join(_UPSERT_COLUMNS)}) VALUES ({placeholders}) "
        f"ON CONFLICT(id) DO UPDATE SET {','.join(set_clauses)}"
    )
    for row in rows:
        conn.execute(sql, [row.get(c) for c in _UPSERT_COLUMNS])
    conn.commit()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def run(
    *,
    sets: set[str] | None,
    langs: set[str] | None,
    limit: int | None,
    skip_images: bool,
    skip_hashes: bool,
    workers: int,
    local_file: str | None,
    batch_size: int,
    sync_token_products: bool = True,
) -> None:
    init_db()
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)

    if local_file:
        print(f"Streaming Scryfall bulk from local file: {local_file}")
        download_uri = ""
    else:
        print("Resolving Scryfall all_cards bulk URI...")
        entry = resolve_all_cards_entry()
        download_uri = entry["download_uri"]
        print(f"  {download_uri}")
        # Fetch to a resumable on-disk cache first, then stream from the file.
        # Streaming-and-parsing off the live HTTP connection cannot survive a
        # mid-download drop; a local file read can.
        cache_dir = IMAGES_DIR.parent / "scryfall_bulk"
        local_file = str(download_bulk_to_disk(download_uri, cache_dir, expected_size=entry.get("size")))
        download_uri = ""

    conn = get_connection()
    processed = 0
    upserted = 0
    batch: list[dict] = []
    token_set_ids: set[str] = set()

    def _flush(batch_rows: list[dict]) -> int:
        if not batch_rows:
            return 0
        if not skip_images:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(_download, r): r for r in batch_rows}
                paths: dict[str, Path | None] = {}
                for fut in as_completed(futures):
                    cid, p = fut.result()
                    paths[cid] = p
            if not skip_hashes:
                for r in batch_rows:
                    p = paths.get(r["id"])
                    if p is not None:
                        _hash_row(r, p)
        upsert_rows(conn, batch_rows)
        return len(batch_rows)

    try:
        for card in stream_bulk_cards(download_uri, local_file=local_file):
            games = card.get("games") or []
            if "paper" not in games:
                continue
            lang = card.get("lang") or "en"
            if langs and lang not in langs:
                continue
            set_code = card.get("set") or ""
            if sets and set_code not in sets:
                continue

            rows = build_rows(card)
            if not rows:
                continue
            batch.extend(rows)
            if card.get("set_type") == "token":
                token_set_ids.add(set_code)
            processed += 1

            if len(batch) >= batch_size:
                upserted += _flush(batch)
                batch = []
                print(f"  processed={processed} printings, upserted={upserted} rows")

            if limit is not None and processed >= limit:
                break

        upserted += _flush(batch)
        if sync_token_products and token_set_ids:
            from app.services.mtg_token_pairs import sync_token_pairs

            try:
                linked = sync_token_pairs(conn, token_set_ids)
                print(f"  linked={linked} token face rows to TCGplayer products")
            except Exception as exc:
                # Scryfall import remains usable offline; a later build/sync can
                # fill this optional marketplace relationship.
                print(f"  warning: could not sync TCGplayer token products: {exc}")
        priced = backfill_foreign_prices(conn)
        print(f"  priced={priced} non-English printings from their English sibling")
    finally:
        conn.close()

    print(f"Done. {processed} paper printings processed, {upserted} rows upserted (game='mtg').")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the MTG slice of the card DB from Scryfall bulk data.")
    parser.add_argument("--sets", type=str, default=None, help="Comma-separated set codes to include (e.g. mid,neo)")
    parser.add_argument("--langs", type=str, default=None, help="Comma-separated Scryfall langs (default: all)")
    parser.add_argument("--limit", type=int, default=None, help="Stop after N source printings (for partial builds)")
    parser.add_argument("--skip-images", action="store_true", help="Skip image download (metadata only)")
    parser.add_argument("--skip-hashes", action="store_true", help="Download images but skip hashing")
    parser.add_argument("--workers", type=int, default=8, help="Concurrent image downloads (default 8)")
    parser.add_argument("--bulk-file", type=str, default=None, help="Use a local bulk JSON file instead of downloading")
    parser.add_argument("--batch-size", type=int, default=200, help="Rows per download/hash/upsert batch")
    parser.add_argument(
        "--skip-token-products",
        action="store_true",
        help="Skip TCGCSV double-sided token product linking",
    )
    args = parser.parse_args()

    sets = {s.strip() for s in args.sets.split(",") if s.strip()} if args.sets else None
    langs = {s.strip() for s in args.langs.split(",") if s.strip()} if args.langs else None

    t0 = time.perf_counter()
    run(
        sets=sets,
        langs=langs,
        limit=args.limit,
        skip_images=args.skip_images,
        skip_hashes=args.skip_hashes,
        workers=args.workers,
        local_file=args.bulk_file,
        batch_size=args.batch_size,
        sync_token_products=not args.skip_token_products,
    )
    print(f"Total time: {time.perf_counter() - t0:.1f}s")


if __name__ == "__main__":
    main()
