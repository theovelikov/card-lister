#!/usr/bin/env python3
"""Restore full-resolution scans that were overwritten by a 200px thumbnail.

Sessions saved before the server-side rotation fix persisted a client-side
canvas blob over the scan preview, leaving a ~147x200 JPEG data URI as the only
copy of the photo (see ``routers/session_store.py`` ``rotate_preview``). Those
slots then fail to publish: eBay rejects any picture under 500px on the longest
side with error 25002, and the UI shows a blurry thumbnail everywhere.

The full-res copy is not lost — eBay hosted it when the card was first listed.
This script pulls each affected slot's pictures back from eBay's CDN, writes
them under ``data/uploads/legacy/`` and repoints the session's ``preview`` /
``backPreview`` at them.

    python scripts/repair_legacy_scan_previews.py                        # dry run
    python scripts/repair_legacy_scan_previews.py --location "Box1 - 23-12" --apply
    python scripts/repair_legacy_scan_previews.py --limit 50 --apply

Slots whose listing has left the eBay cache cannot be repaired from here; they
are reported, not touched. Re-running is safe: anything already pointing at
``/uploads/`` is skipped. ``--apply`` backs up ``session_store.db`` first.

The eBay env defaults to production, because the CLI's ``EBAY_USE_SANDBOX``
default does not match the running app — pass ``--env`` to pick deliberately.
This makes no eBay API calls, only plain CDN image fetches.
"""

from __future__ import annotations

import argparse
import io
import json
import shutil
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import DATA_DIR
from app.services import listing_images

SESSION_DB = DATA_DIR / "session_store.db"
INVENTORY_DB = DATA_DIR / "inventory.db"
LEGACY_DIR = DATA_DIR / "uploads" / "legacy"


@dataclass
class Slot:
    """One session card whose only photo is an inline thumbnail."""

    session_id: str
    user_id: str
    card_id: str
    storage_location: str
    has_back: bool
    sources: dict[str, str] = field(default_factory=dict)  # side -> hosted URL


def _find_thumbnail_slots(location: str | None, session: str | None) -> list[Slot]:
    """Session cards whose ``preview`` is an inline ``data:`` URI.

    Uses json_each/json_extract projection so the multi-megabyte session blobs
    never reach Python (session_store.db is ~500 MB).
    """
    conn = sqlite3.connect(f"file:{SESSION_DB}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            """
            SELECT s.id,
                   s.user_id,
                   json_extract(c.value, '$.id'),
                   json_extract(c.value, '$.storage.locationLabel') || '-'
                     || json_extract(c.value, '$.storage.position'),
                   substr(json_extract(c.value, '$.backPreview'), 1, 5)
            FROM session_store s, json_each(s.data, '$.cards') c
            WHERE substr(json_extract(c.value, '$.preview'), 1, 5) = 'data:'
              AND json_extract(c.value, '$.storage.locationLabel') IS NOT NULL
              AND json_extract(c.value, '$.storage.position') IS NOT NULL
            """
        ).fetchall()
    finally:
        conn.close()

    slots = [
        Slot(session_id=sid, user_id=uid, card_id=cid, storage_location=loc, has_back=(back == "data:"))
        for sid, uid, cid, loc, back in rows
        if cid
    ]
    if location:
        slots = [s for s in slots if s.storage_location == location]
    if session:
        slots = [s for s in slots if s.session_id == session]
    return slots


def _inventory_pictures(env: str) -> dict[str, list[str]]:
    """storage_location -> the listing's hosted pictures, front first.

    Prefers the cache's full picture list (front and back); falls back to the
    single gallery URL backfilled onto the inventory row.
    """
    cache_path = DATA_DIR / f"ebay_inventory_cache_{env}.json"
    if not cache_path.exists():
        raise SystemExit(f"No cache file at {cache_path}")
    cache = json.loads(cache_path.read_text())
    by_item: dict[str, list[str]] = {}
    for item in cache.get("items", []):
        item_id = item.get("item_id")
        urls = [u for u in (item.get("image_urls") or []) if u]
        if item_id and urls:
            by_item[item_id] = urls

    conn = sqlite3.connect(f"file:{INVENTORY_DB}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT storage_location, ebay_item_id, image_url FROM inventory").fetchall()
    finally:
        conn.close()

    pictures: dict[str, list[str]] = {}
    for row in rows:
        urls = by_item.get(row["ebay_item_id"] or "", [])
        if not urls and row["image_url"]:
            urls = [row["image_url"]]
        if urls and row["storage_location"] not in pictures:
            pictures[row["storage_location"]] = urls
    return pictures


def _plan(slots: list[Slot], pictures: dict[str, list[str]]) -> tuple[list[Slot], dict[str, int]]:
    """Attach a usable source URL per side; report why slots were skipped."""
    skipped: dict[str, int] = {"no_listing_picture": 0, "picture_too_small": 0}
    planned: list[Slot] = []
    for slot in slots:
        urls = [listing_images.upgrade_variant(u) for u in pictures.get(slot.storage_location, [])]
        if not urls:
            skipped["no_listing_picture"] += 1
            continue
        usable = [u for u in urls if listing_images.is_publishable(u)]
        if not usable:
            skipped["picture_too_small"] += 1
            continue
        slot.sources["front"] = usable[0]
        if slot.has_back and len(usable) > 1:
            slot.sources["back"] = usable[1]
        planned.append(slot)
    return planned, skipped


def _fetch_largest(client: httpx.Client, url: str) -> bytes:
    """Fetch the biggest version eBay still serves for this picture.

    The listing variant ($_12) is capped at 500px, but the full original is one
    variant away — that's the scan we're trying to get back. Falls back to the
    listing variant if the original 404s.
    """
    candidates = [listing_images.original_url(url), url]
    last_error: Exception | None = None
    for candidate in candidates:
        try:
            resp = client.get(candidate, timeout=30.0)
            resp.raise_for_status()
            return resp.content
        except Exception as exc:
            last_error = exc
    raise last_error if last_error else RuntimeError("no candidate URL")


def _download(client: httpx.Client, slot: Slot) -> tuple[Slot, dict[str, Path], str | None]:
    """Fetch each side, verify it clears the minimum, write it under uploads/legacy."""
    from PIL import Image

    written: dict[str, Path] = {}
    for side, url in slot.sources.items():
        try:
            content = _fetch_largest(client, url)
            with Image.open(io.BytesIO(content)) as img:
                if max(img.size) < listing_images.MIN_LONGEST_SIDE:
                    return slot, {}, f"downloaded {side} is {img.width}x{img.height}"
                suffix = (img.format or "JPEG").lower().replace("jpeg", "jpg")
        except Exception as exc:
            return slot, {}, f"{side}: {exc}"
        path = LEGACY_DIR / slot.session_id / f"{slot.card_id}-{side}.{suffix}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        written[side] = path
    return slot, written, None


def _apply_to_sessions(repaired: list[tuple[Slot, dict[str, Path]]]) -> int:
    """Repoint preview/backPreview at the restored files, one session at a time."""
    by_session: dict[tuple[str, str], list[tuple[Slot, dict[str, Path]]]] = {}
    for slot, written in repaired:
        by_session.setdefault((slot.session_id, slot.user_id), []).append((slot, written))

    updated = 0
    conn = sqlite3.connect(SESSION_DB, timeout=60.0)
    # The app usually holds this db open; wait for its writes rather than failing.
    conn.execute("PRAGMA busy_timeout = 60000")
    try:
        for (session_id, user_id), entries in by_session.items():
            row = conn.execute(
                "SELECT data FROM session_store WHERE id = ? AND user_id = ?", (session_id, user_id)
            ).fetchone()
            if not row:
                continue
            data = json.loads(row[0])
            wanted = {slot.card_id: written for slot, written in entries}
            touched = False
            for card in data.get("cards", []):
                written = wanted.get(card.get("id"))
                if not written:
                    continue
                for side, path in written.items():
                    field_name = "backPreview" if side == "back" else "preview"
                    card[field_name] = f"/uploads/legacy/{session_id}/{path.name}"
                    touched = True
                updated += 1
            if touched:
                conn.execute(
                    "UPDATE session_store SET data = ? WHERE id = ? AND user_id = ?",
                    (json.dumps(data), session_id, user_id),
                )
        conn.commit()
    finally:
        conn.close()
    return updated


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the repairs (default is a dry run)")
    parser.add_argument("--limit", type=int, help="repair at most N slots")
    parser.add_argument("--location", help="a single storage_location, e.g. 'Box1 - 23-12'")
    parser.add_argument("--session", help="restrict to one session id")
    parser.add_argument("--env", default="production", choices=["production", "sandbox"])
    parser.add_argument("--workers", type=int, default=8, help="concurrent downloads")
    args = parser.parse_args()

    slots = _find_thumbnail_slots(args.location, args.session)
    print(f"{len(slots)} slot(s) whose only photo is an inline thumbnail")
    if not slots:
        return

    planned, skipped = _plan(slots, _inventory_pictures(args.env))
    print(f"  {len(planned)} repairable from the {args.env} listing cache")
    for reason, count in skipped.items():
        if count:
            print(f"  {count} skipped: {reason}")
    if args.limit:
        planned = planned[: args.limit]
        print(f"  limited to {len(planned)}")
    if not planned:
        return

    if not args.apply:
        for slot in planned[:10]:
            sides = ", ".join(f"{side} <- {url}" for side, url in slot.sources.items())
            print(f"  {slot.storage_location}: {sides}")
        if len(planned) > 10:
            print(f"  … and {len(planned) - 10} more")
        print("\nDry run — pass --apply to download and repoint the previews.")
        return

    backup = SESSION_DB.with_suffix(f".db.bak-{time.strftime('%Y%m%d-%H%M%S')}")
    print(f"Backing up {SESSION_DB.name} -> {backup.name} …")
    shutil.copy2(SESSION_DB, backup)

    repaired: list[tuple[Slot, dict[str, Path]]] = []
    failures: list[str] = []
    with httpx.Client(follow_redirects=True) as client, ThreadPoolExecutor(max_workers=args.workers) as pool:
        for slot, written, error in pool.map(lambda s: _download(client, s), planned):
            if error:
                failures.append(f"{slot.storage_location}: {error}")
            elif written:
                repaired.append((slot, written))

    updated = _apply_to_sessions(repaired)
    print(f"Repaired {updated} slot(s); {len(failures)} download failure(s)")
    for failure in failures[:20]:
        print(f"  {failure}")


if __name__ == "__main__":
    main()
