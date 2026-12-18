#!/usr/bin/env python3
"""Relink cards whose front preview was downgraded to a base64 thumbnail.

A browser-side rotation replaces a card's ``/uploads/...`` front preview with a
canvas blob, and the next session save keeps only a 200px data-uri thumbnail of
it. The card is then severed from its full-resolution scan on disk: rotation
falls back to turning the thumbnail, and re-identification reads whatever stale
copy sits in that browser's IndexedDB — which is how a card can be rotated and
rescanned repeatedly and never move off a wrong match.

The scans themselves are untouched by all this, so the repair is to put the path
back. A card's two scans are consecutive files, but which one comes first is a
property of how the box was fed, and it can change part-way through a session —
so the offset is taken from the nearest intact row rather than assumed, and the
candidate must exist on disk and belong to no other card.

Usage:
    .venv/bin/python scripts/repair_thumbnail_previews.py                  # report
    .venv/bin/python scripts/repair_thumbnail_previews.py --apply
    .venv/bin/python scripts/repair_thumbnail_previews.py --session MTG2-18 --apply
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import re
import sqlite3
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import DATA_DIR
from app.services.scan_image_prep import rotate_image_file

SESSION_DB = DATA_DIR / "session_store.db"
UPLOADS = DATA_DIR / "uploads"
_NUMBERED = re.compile(r"^(?P<stem>.*?)(?P<num>\d+)(?P<ext>\.[A-Za-z0-9]+)$")
# A thumbnail and the scan it was made from correlate around 0.99 at the right
# angle; anything near this floor means the derived path is the wrong card.
MIN_CONFIDENCE = 0.9


def _front_from_back(back: str, offset: int) -> str | None:
    """The front path for a back path, under this session's numbering offset."""
    m = _NUMBERED.match(back)
    if not m:
        return None
    width = len(m.group("num"))
    return f"{m.group('stem')}{int(m.group('num')) + offset:0{width}d}{m.group('ext')}"


def _offsets(cards: list[dict]) -> dict[int, int]:
    """Each intact row's front-minus-back file number, keyed by its index.

    Front-first and back-first stretches can coexist in one session, so this
    stays a per-row measurement rather than a session-wide constant.
    """
    measured: dict[int, int] = {}
    for i, card in enumerate(cards):
        front, back = card.get("preview") or "", card.get("backPreview") or ""
        if not front.startswith("/uploads/") or not back.startswith("/uploads/"):
            continue
        fm, bm = _NUMBERED.match(front), _NUMBERED.match(back)
        if not fm or not bm:
            continue
        measured[i] = int(fm.group("num")) - int(bm.group("num"))
    return measured


def _nearest_offset(measured: dict[int, int], index: int) -> int | None:
    """The offset of the intact row closest to ``index``, if its neighbours agree."""
    if not measured:
        return None
    best = min(measured, key=lambda i: (abs(i - index), i))
    distance = abs(best - index)
    agreeing = {off for i, off in measured.items() if abs(i - index) <= distance + 2}
    return measured[best] if len(agreeing) == 1 else None


def _upload_file(preview: str) -> Path:
    return UPLOADS / preview.split("/uploads/", 1)[1]


def _fingerprint(image: Image.Image) -> np.ndarray:
    return np.asarray(image.convert("L").resize((32, 32)), dtype=float).ravel()


def _thumbnail_rotation(thumbnail_uri: str, path: Path) -> tuple[int, float]:
    """How far the thumbnail was turned from the file, in clockwise quarter turns.

    The thumbnail is all that survives of the rotation the user applied, and it
    is a downsized copy of this very scan, so the two match closely at exactly
    one of the four cardinal angles. The correlation comes back with the answer
    so the caller can refuse a pairing that is not in fact the same picture.
    """
    thumbnail = Image.open(io.BytesIO(base64.b64decode(thumbnail_uri.split(",", 1)[1])))
    target = _fingerprint(thumbnail)
    with Image.open(path) as scan:
        scored = [
            (float(np.corrcoef(target, _fingerprint(scan.rotate(degrees, expand=True)))[0, 1]), degrees)
            for degrees in (0, 90, 180, 270)
        ]
    confidence, degrees_ccw = max(scored)
    return ((360 - degrees_ccw) // 90) % 4, confidence


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", help="only this session name (substring match)")
    ap.add_argument("--apply", action="store_true", help="write the repaired previews back")
    args = ap.parse_args()

    conn = sqlite3.connect(SESSION_DB)
    rows = conn.execute("select id, name, data from session_store").fetchall()

    total = 0
    for session_id, name, blob in rows:
        if args.session and args.session.lower() not in (name or "").lower():
            continue
        data = json.loads(blob)
        cards = data.get("cards") or []
        broken = [(i, c) for i, c in enumerate(cards) if (c.get("preview") or "").startswith("data:")]
        if not broken:
            continue

        measured = _offsets(cards)
        claimed = {c.get("preview") for c in cards} | {c.get("backPreview") for c in cards}

        repairs: list[tuple[dict, str, int]] = []
        for index, card in broken:
            label = ((card.get("result") or {}).get("top_match") or {}).get("card", {}).get("name", "?")
            back = card.get("backPreview") or ""
            offset = _nearest_offset(measured, index)
            front = _front_from_back(back, offset) if back.startswith("/uploads/") and offset else None
            if not front:
                print(f"  {name} / {card['id']} ({label}): no neighbouring row to derive the front from — skipped")
                continue
            if not _upload_file(front).is_file():
                print(f"  {name} / {card['id']} ({label}): {front} is missing on disk — skipped")
                continue
            if front in claimed:
                print(f"  {name} / {card['id']} ({label}): {front} already belongs to another card — skipped")
                continue
            turns, confidence = _thumbnail_rotation(card["preview"], _upload_file(front))
            if confidence < MIN_CONFIDENCE:
                print(
                    f"  {name} / {card['id']} ({label}): {front} is not the same picture as the thumbnail (r={confidence:.2f}) — skipped"
                )
                continue
            repairs.append((card, front, turns))
            claimed.add(front)
            turned = f", re-applying {turns * 90}° of rotation" if turns else ""
            print(
                f"  {name} / {card['id']} ({label}): thumbnail -> {front} (front = back{offset:+d}, r={confidence:.2f}{turned})"
            )

        print(f"{name}: {len(repairs)}/{len(broken)} repairable")
        total += len(repairs)

        if args.apply and repairs:
            for card, front, turns in repairs:
                # The thumbnail carries a rotation the file on disk never got.
                # Turning the file is what makes the relink invisible: the card
                # keeps the orientation its owner left it in, and now that
                # orientation is the full-resolution scan everything else reads.
                if turns:
                    rotate_image_file(_upload_file(front), turns)
                card["preview"] = front
            conn.execute(
                "update session_store set data = ? where id = ?",
                (json.dumps(data), session_id),
            )
            conn.commit()
            print(f"{name}: wrote {len(repairs)} previews")

    print(f"\n{total} card(s) {'repaired' if args.apply else 'repairable'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
