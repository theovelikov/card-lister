#!/usr/bin/env python3
"""Build the labeled dataset for finish-PATTERN classification.

READ-ONLY: opens inventory.db and session_store.db read-only; writes only the
output CSV. Joins inventory rows that have a user-set finish and a
storage_location to their FRONT scan (enhanced preview under uploads/ plus the
raw watcher scan under the watch dirs' _processed/ folders when it still
exists), the identified card (set_id, name), and the card's candidate finishes
(same ``get_available_finishes`` the estimator decides among).

Finish labels are normalized by longest-prefix match against the canonical
finish vocabulary: listing titles leak stat suffixes into the finish column
("Quick Ball Reverse Holo 70 Fire" -> "Quick Ball Reverse Holo").

Usage:
    .venv/bin/python scripts/build_finish_pattern_dataset.py [--out PATH]
        [--watch-dir DIR ...] [--limit N]
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import app.db.inventory_db  # noqa: F401  (resolves settings_db circular import)
from app.config import DATA_DIR
from app.models.card import Card
from app.services import scan_preview_index
from app.services.finish_estimation import VALID_FINISHES, get_available_finishes

DEFAULT_WATCH_DIRS = [
    Path.home() / "Documents" / "Pokemon Card Lister" / "TCG",
    Path.home() / "Documents" / "Pokemon Card Lister" / "EBAY",
]

# Aliases seen in real inventory data that longest-prefix matching alone
# cannot repair (typos / spacing / casing variants of canonical labels).
_LABEL_ALIASES = {
    "pokeball holo": "Poke Ball Holo",
    "normal pokeball holo": "Poke Ball Holo",
    "cosmos": "Cosmos Holo",
    "cosmos hol": "Cosmos Holo",
    "cosmos foil holo": "Cosmos Holo",
    "cosmos holo holo": "Cosmos Holo",
}

# Longest labels first so "Poke Ball Reverse Holo" wins over "Reverse Holo".
_CANONICAL = sorted(VALID_FINISHES, key=len, reverse=True)


def normalize_finish(raw: str | None) -> str | None:
    """Canonical finish label for a possibly title-polluted inventory value."""
    if not raw:
        return None
    cleaned = raw.strip()
    alias = _LABEL_ALIASES.get(cleaned.lower())
    if alias:
        return alias
    lower = cleaned.lower()
    for label in _CANONICAL:
        ll = label.lower()
        if lower == ll or lower.startswith(ll + " "):
            return label
    # "Cosmos Holo (2)" style parentheticals
    for label in _CANONICAL:
        if lower.startswith(label.lower() + " ("):
            return label
    return None


def raw_scan_path(preview_url: str, watch_dirs: list[Path]) -> Path | None:
    """Map /uploads/watcher/<prefix>/<subfolder>/<file> to the surviving raw
    scan in <watch_dir>/<subfolder>/_processed/<file>, if any."""
    parts = preview_url.strip("/").split("/")
    # uploads / watcher / w1 / Box3-19 / img_0443.png
    if len(parts) < 5 or parts[1] != "watcher":
        return None
    subfolder, fname = parts[3], parts[4]
    for wd in watch_dirs:
        cand = wd / subfolder / "_processed" / fname
        if cand.exists():
            return cand
    return None


def load_slots(limit: int | None) -> list[sqlite3.Row]:
    conn = sqlite3.connect(f"file:{DATA_DIR / 'inventory.db'}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT storage_location, finish, MAX(id) AS max_id
            FROM inventory
            WHERE storage_location IS NOT NULL AND storage_location != ''
              AND finish IS NOT NULL AND finish != ''
            GROUP BY storage_location
            ORDER BY max_id DESC
            """
        ).fetchall()
    finally:
        conn.close()
    return rows[:limit] if limit else rows


def card_for_slot(location: str) -> dict | None:
    """$.result.top_match.card JSON for the slot's session card, or None."""
    ref = scan_preview_index.lookup(location)
    if ref is None:
        return None
    session_id, card_id = ref
    try:
        with sqlite3.connect(f"file:{scan_preview_index._DB_PATH}?mode=ro", uri=True) as conn:
            row = conn.execute(
                """
                SELECT json_extract(c.value, '$.result.top_match.card')
                FROM session_store s, json_each(s.data, '$.cards') c
                WHERE s.id = ? AND json_extract(c.value, '$.id') = ?
                LIMIT 1
                """,
                (session_id, card_id),
            ).fetchone()
    except sqlite3.Error:
        return None
    if not row or not row[0]:
        return None
    try:
        return json.loads(row[0])
    except ValueError:
        return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=BACKEND_DIR / "data" / "finish_pattern_dataset.csv")
    ap.add_argument("--watch-dir", type=Path, action="append", default=None)
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()
    watch_dirs = args.watch_dir or DEFAULT_WATCH_DIRS

    uploads = DATA_DIR / "uploads"
    slots = load_slots(args.limit)
    print(f"labeled slots: {len(slots)}")

    n_written = n_unnormalized = n_no_preview = n_raw = 0
    with args.out.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "location",
                "finish",
                "finish_raw",
                "preview_path",
                "raw_scan_path",
                "set_id",
                "card_name",
                "rarity",
                "candidates",
            ]
        )
        for r in slots:
            loc, raw_label = r["storage_location"], r["finish"]
            finish = normalize_finish(raw_label)
            if finish is None:
                n_unnormalized += 1
                continue
            preview = scan_preview_index.get_preview(loc, side="front")
            if not preview or preview.startswith("data:"):
                n_no_preview += 1
                continue
            preview_path = uploads / preview.replace("/uploads/", "")
            if not preview_path.exists():
                n_no_preview += 1
                continue
            raw_path = raw_scan_path(preview, watch_dirs)
            if raw_path:
                n_raw += 1
            card_dict = card_for_slot(loc)
            set_id = card_name = rarity = ""
            candidates: list[str] = []
            if card_dict:
                set_id = card_dict.get("set_id") or ""
                card_name = card_dict.get("name") or ""
                rarity = card_dict.get("rarity") or ""
                try:
                    candidates = get_available_finishes(Card.model_validate(card_dict))
                except Exception:
                    candidates = []
            w.writerow(
                [
                    loc,
                    finish,
                    raw_label,
                    str(preview_path),
                    str(raw_path or ""),
                    set_id,
                    card_name,
                    rarity,
                    ";".join(candidates),
                ]
            )
            n_written += 1

    print(f"written: {n_written}  raw_scan_available: {n_raw}")
    print(f"skipped: unnormalized_label={n_unnormalized}  no_preview={n_no_preview}")
    print(f"output: {args.out}")


if __name__ == "__main__":
    main()
