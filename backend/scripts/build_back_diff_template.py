#!/usr/bin/env python3
"""Build the canonical back-diff template from a session's cleanest raw backs.

Picks the N backs the condition estimator graded NM with the LOWEST wear
scores (i.e. the most trustworthy clean prints), builds the iteratively
refined median template, and writes ``data/back_diff_template.npz``.

Rebuild whenever the scanner (or its glass) changes — the template encodes
scanner-specific illumination/response.

Usage:
    .venv/bin/python scripts/build_back_diff_template.py \
        [--session-id watcher-w1-box5-27] \
        [--raw-dir "/path/to/box/_processed"] [--limit 40]
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from PIL import Image

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import app.db.inventory_db  # noqa: F401  (resolves settings_db circular import)
from app.services.back_diff import TEMPLATE_PATH, build_template


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--session-id", default="watcher-w1-box5-27")
    ap.add_argument("--user-id", default="dev-user")
    ap.add_argument(
        "--raw-dir",
        default=str(Path.home() / "Documents" / "Pokemon Card Lister" / "EBAY" / "Box5-27" / "_processed"),
        help="Folder with the RAW back scans whose basenames match backPreview",
    )
    ap.add_argument("--limit", type=int, default=40, help="clean backs to stack")
    args = ap.parse_args()

    raw_dir = Path(args.raw_dir)
    conn = sqlite3.connect(f"file:{BACKEND_DIR}/data/session_store.db?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT data FROM session_store WHERE id = ? AND user_id = ?",
        (args.session_id, args.user_id),
    ).fetchone()
    conn.close()
    if row is None:
        sys.exit(f"session not found: {args.session_id}")
    cards = json.loads(row["data"]).get("cards", [])

    candidates: list[tuple[float, Path]] = []
    for c in cards:
        est = (c.get("result") or {}).get("condition_estimate") or {}
        if est.get("condition") != "NM":
            continue
        p = raw_dir / Path(c.get("backPreview") or "").name
        if p.is_file():
            candidates.append((float(est.get("score", 99.0)), p))
    candidates.sort()
    picks = [p for _, p in candidates[: args.limit]]
    print(f"stacking {len(picks)} cleanest NM backs (of {len(candidates)} candidates)")

    images = [Image.open(p).convert("RGB") for p in picks]
    n, cc = build_template(images)
    print(f"template written to {TEMPLATE_PATH}: {n} backs stacked, median align cc {cc:.3f}")


if __name__ == "__main__":
    main()
