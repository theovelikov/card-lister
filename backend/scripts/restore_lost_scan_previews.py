"""Restore session thumbnails that a browser save blanked.

Pre-server-ingest sessions kept their scans as browser ``blob:`` urls, and
``serializePreview`` used to persist ``""`` when one of those urls was revoked
before the save read it (a rotate/enhance racing the save). The card keeps its
match but loses the scan: an empty ``preview`` or ``backPreview``.

The raw scans are still on disk in the scan folder the box was scanned into, in
front/back order, so the lost side can be rebuilt from position: card *i* owns
files ``2i`` (front) and ``2i+1`` (back) of the natural-sorted folder. This
rebuilds the same thumbnail the browser would have written -- normalized, 200px,
JPEG -- and writes it back into the session row.

Usage:
    python -m scripts.restore_lost_scan_previews SESSION_ID SCAN_DIR [--apply]
                                                 [--dump-dir DIR]

Defaults to a dry run. ``--dump-dir`` writes the rebuilt thumbnails out as files
so they can be eyeballed against the card they claim to be before applying.
"""

from __future__ import annotations

import argparse
import base64
import json
import sqlite3
import sys
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image

from app.services.preprocessing import normalize_scan

DB_PATH = Path(__file__).resolve().parents[1] / "data" / "session_store.db"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".heic", ".heif"}

# Matches the browser's resizeBlobForPreview(maxDim = 200, quality = 0.6).
PREVIEW_MAX_DIM = 200
PREVIEW_QUALITY = 60


def natural_key(path: Path) -> tuple:
    """Sort like the browser's localeCompare(..., {numeric: true})."""
    parts = []
    digits = ""
    for ch in path.name:
        if ch.isdigit():
            digits += ch
        else:
            if digits:
                parts.append((1, int(digits)))
                digits = ""
            parts.append((0, ch.lower()))
    if digits:
        parts.append((1, int(digits)))
    return tuple(parts)


def build_thumbnail(path: Path) -> str:
    """Rebuild the data-uri thumbnail the browser would have persisted.

    Deliberately no auto-orientation: these scans come off the flatbed upright,
    and orient_scan reads rotated card text as a rotated card -- it turns an
    upright Saga (whose art and chapter text run sideways) 270 degrees onto its
    side. Trusting the scanner keeps the thumbnail true to the scan, and the
    review UI can rotate anything that does come in crooked.
    """
    img = normalize_scan(Image.open(path).convert("RGB"))
    img.thumbnail((PREVIEW_MAX_DIM, PREVIEW_MAX_DIM))
    buf = BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=PREVIEW_QUALITY)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("session_id")
    ap.add_argument("scan_dir", type=Path)
    ap.add_argument("--apply", action="store_true", help="write to the session store (default: dry run)")
    ap.add_argument("--dump-dir", type=Path, help="also write the rebuilt thumbnails here as .jpg files")
    args = ap.parse_args()

    scans = sorted((p for p in args.scan_dir.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES), key=natural_key)
    conn = sqlite3.connect(DB_PATH)
    row = conn.execute("select data from session_store where id = ?", (args.session_id,)).fetchone()
    if row is None:
        print(f"session {args.session_id} not found in {DB_PATH}")
        return 1

    session = json.loads(row[0])
    cards = session.get("cards") or []
    if len(scans) != 2 * len(cards):
        print(f"refusing to guess: {len(scans)} scans for {len(cards)} cards (expected {2 * len(cards)})")
        return 1

    repaired = 0
    for i, card in enumerate(cards):
        for side, key, scan in (("front", "preview", scans[2 * i]), ("back", "backPreview", scans[2 * i + 1])):
            if card.get(key):
                continue
            name = ((card.get("result") or {}).get("top_match") or {}).get("card", {}).get("name")
            print(f"card {i + 1} ({name}): {side} <- {scan.name}")
            thumb = build_thumbnail(scan)
            card[key] = thumb
            repaired += 1
            if args.dump_dir:
                args.dump_dir.mkdir(parents=True, exist_ok=True)
                out = args.dump_dir / f"card{i + 1}_{side}.jpg"
                out.write_bytes(base64.b64decode(thumb.split(",", 1)[1]))

    if repaired == 0:
        print("nothing to restore")
        return 0

    if not args.apply:
        print(f"\ndry run: {repaired} thumbnail(s) rebuilt, session not written (pass --apply)")
        return 0

    session["updatedAt"] = datetime.now(UTC).isoformat()
    conn.execute(
        "update session_store set data = ?, updated_at = ? where id = ?",
        (json.dumps(session), session["updatedAt"], args.session_id),
    )
    conn.commit()
    print(f"\nrestored {repaired} thumbnail(s) in {args.session_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
