"""Restore full-resolution previews for scans that were rotated in the browser.

Rotating a card in the review UI used to re-render the scan onto a canvas, which
replaced its ``/uploads/...`` preview with a blob URL.  The next session save
then persisted that blob as a 200px JPEG thumbnail and kept the full-res copy
only in that browser's IndexedDB — so on any other browser (or after eviction)
the card renders as a blurry upscale.

This repairs those cards: it finds the orphaned original under ``uploads/``,
confirms it really is the same image by matching the thumbnail against all four
orientations, rotates the file on disk to the orientation the user chose, and
points the card back at the ``/uploads`` path.

Usage:
    python -m scripts.repair_rotated_scan_previews            # dry run
    python -m scripts.repair_rotated_scan_previews --apply
    python -m scripts.repair_rotated_scan_previews --session watcher-w1-box7-16
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import re
import sqlite3
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import DATA_DIR
from app.services.scan_image_prep import rotate_image_file

DB_PATH = DATA_DIR / "session_store.db"
UPLOADS_DIR = DATA_DIR / "uploads"

# Correlation of the thumbnail against the candidate original, per orientation.
# The pair is the same image (JPEG-recompressed at 200px), so the right
# orientation scores far above the others.
MIN_CORRELATION = 0.80
MIN_MARGIN = 0.05

_TRAILING_NUMBER = re.compile(r"^(.*?)(\d+)$")


@dataclass
class Repair:
    session_id: str
    card_id: str
    side: str
    preview_path: str
    file_path: str
    quarter_turns: int
    correlation: float
    thumb_signature: np.ndarray


@dataclass
class Skip:
    session_id: str
    card_id: str
    side: str
    reason: str


@dataclass
class Plan:
    repairs: list[Repair] = field(default_factory=list)
    skips: list[Skip] = field(default_factory=list)
    # File -> the clockwise quarter-turns to apply, applied once even when
    # several sessions (e.g. a combined session) reference the same scan.
    rotations: dict[str, int] = field(default_factory=dict)


def _fingerprint(img: Image.Image) -> np.ndarray:
    """A 64x64 grayscale signature, aspect deliberately squashed so the four
    orientations stay comparable."""
    small = img.convert("L").resize((64, 64), Image.Resampling.BILINEAR)
    arr = np.asarray(small, dtype=np.float64).ravel()
    arr -= arr.mean()
    norm = np.linalg.norm(arr)
    return arr / norm if norm else arr


def _best_orientation(thumb: Image.Image, original: Image.Image) -> tuple[int, float, float]:
    """Return (clockwise quarter-turns, correlation, runner-up correlation)."""
    target = _fingerprint(thumb)
    scores: list[float] = []
    for turns in range(4):
        rotated = original if turns == 0 else original.rotate(-90 * turns, expand=True)
        scores.append(float(np.dot(target, _fingerprint(rotated))))
    best = int(np.argmax(scores))
    runner_up = max(s for i, s in enumerate(scores) if i != best)
    return best, scores[best], runner_up


def _decode_data_url(value: str) -> Image.Image | None:
    try:
        payload = value.split(",", 1)[1]
        return Image.open(io.BytesIO(base64.b64decode(payload)))
    except Exception:
        return None


def _sibling_candidate(partner_preview: str, delta: int, referenced: set[str]) -> Path | None:
    """The orphaned scan next to the card's surviving side.

    Scans land in the uploads dir as a numbered front/back sequence, so the
    missing side is the file numbered one either side of its partner — and,
    since its card no longer points at it, nothing else references it.
    """
    rel = partner_preview.split("/uploads/", 1)[1]
    partner_path = UPLOADS_DIR / rel
    match = _TRAILING_NUMBER.match(partner_path.stem)
    if not match:
        return None
    prefix, digits = match.groups()
    candidate = partner_path.with_name(f"{prefix}{int(digits) + delta:0{len(digits)}d}{partner_path.suffix}")
    if not candidate.is_file():
        return None
    if str(candidate) in referenced:
        return None
    return candidate


def _referenced_files(cards: list[dict]) -> set[str]:
    files: set[str] = set()
    for card in cards:
        for key in ("preview", "backPreview"):
            value = card.get(key) or ""
            if "/uploads/" in value:
                files.add(str(UPLOADS_DIR / value.split("/uploads/", 1)[1]))
    return files


def build_plan(conn: sqlite3.Connection, session_filter: str | None) -> tuple[Plan, dict[str, dict]]:
    plan = Plan()
    sessions: dict[str, dict] = {}

    for session_id, raw in conn.execute("SELECT id, data FROM session_store"):
        if session_filter and session_id != session_filter:
            continue
        data = json.loads(raw)
        cards = data.get("cards", [])
        referenced = _referenced_files(cards)
        touched = False

        if not referenced:
            # Browser-upload session: the scans never existed server-side, so
            # its thumbnails are all there has ever been. Nothing to repair.
            plan.skips.append(Skip(session_id, "*", "session", "browser-upload session, no server-hosted scans"))
            continue

        for card in cards:
            # delta: where the missing side sits in the numbered scan sequence
            # relative to the side that survived.
            for side, key, other_key, delta in (
                ("front", "preview", "backPreview", -1),
                ("back", "backPreview", "preview", 1),
            ):
                value = card.get(key) or ""
                if not value.startswith("data:"):
                    continue
                partner = card.get(other_key) or ""
                if "/uploads/" not in partner:
                    plan.skips.append(Skip(session_id, card["id"], side, "no server-hosted partner scan"))
                    continue

                candidate = _sibling_candidate(partner, delta, referenced)
                if candidate is None:
                    plan.skips.append(
                        Skip(session_id, card["id"], side, "no orphaned original next to the partner scan")
                    )
                    continue

                thumb = _decode_data_url(value)
                if thumb is None:
                    plan.skips.append(Skip(session_id, card["id"], side, "thumbnail could not be decoded"))
                    continue

                with Image.open(candidate) as original:
                    original.load()
                    turns, score, runner_up = _best_orientation(thumb, original)

                if score < MIN_CORRELATION or score - runner_up < MIN_MARGIN:
                    plan.skips.append(
                        Skip(session_id, card["id"], side, f"weak match (corr={score:.2f}, next={runner_up:.2f})")
                    )
                    continue

                rel_url = "/uploads/" + str(candidate.relative_to(UPLOADS_DIR))
                previous = plan.rotations.get(str(candidate))
                if previous is not None and previous != turns:
                    plan.skips.append(Skip(session_id, card["id"], side, "conflicting rotations for the same scan"))
                    continue
                plan.rotations[str(candidate)] = turns
                plan.repairs.append(
                    Repair(
                        session_id,
                        card["id"],
                        side,
                        rel_url,
                        str(candidate),
                        turns,
                        score,
                        _fingerprint(thumb),
                    )
                )
                card[key] = rel_url
                referenced.add(str(candidate))
                touched = True

        if touched:
            sessions[session_id] = data

    return plan, sessions


def apply_plan(conn: sqlite3.Connection, plan: Plan, sessions: dict[str, dict]) -> list[Repair]:
    """Rotate the originals, repoint the cards, and return any repair whose
    on-disk result no longer matches the thumbnail it was matched against."""
    for path, turns in plan.rotations.items():
        if turns:
            rotate_image_file(Path(path), turns)

    bad: list[Repair] = []
    for repair in plan.repairs:
        with Image.open(repair.file_path) as rotated:
            rotated.load()
            score = float(np.dot(repair.thumb_signature, _fingerprint(rotated)))
        if score < MIN_CORRELATION:
            bad.append(repair)

    for session_id, data in sessions.items():
        conn.execute(
            "UPDATE session_store SET data = ? WHERE id = ?",
            (json.dumps(data), session_id),
        )
    conn.commit()
    return bad


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the repairs (default: dry run)")
    parser.add_argument("--session", help="limit to a single session id")
    args = parser.parse_args()

    conn = sqlite3.connect(DB_PATH)
    try:
        plan, sessions = build_plan(conn, args.session)

        by_session: dict[str, list[Repair]] = defaultdict(list)
        for repair in plan.repairs:
            by_session[repair.session_id].append(repair)
        for session_id in sorted(by_session):
            repairs = by_session[session_id]
            print(f"{session_id}: {len(repairs)} card(s)")
            for repair in repairs:
                print(
                    f"  {repair.card_id} -> {repair.preview_path} ({repair.quarter_turns * 90}°, corr={repair.correlation:.2f})"
                )

        reasons: dict[str, int] = defaultdict(int)
        for skip in plan.skips:
            reasons[skip.reason] += 1
        if reasons:
            print("\nSkipped:")
            for reason, count in sorted(reasons.items(), key=lambda kv: -kv[1]):
                print(f"  {count:>5}  {reason}")

        print(f"\n{len(plan.repairs)} card(s) repairable across {len(sessions)} session(s)")
        if args.apply:
            bad = apply_plan(conn, plan, sessions)
            print(f"Applied. {len(plan.repairs) - len(bad)}/{len(plan.repairs)} verified against their thumbnails.")
            for repair in bad:
                print(f"  VERIFY FAILED {repair.session_id} {repair.card_id} {repair.preview_path}")
        else:
            print("Dry run — re-run with --apply to write.")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
