#!/usr/bin/env python3
"""Calibrate/validate the front-scan FINISH estimator against real labels.

READ-ONLY: opens inventory.db and session_store.db in read-only mode and never
writes anything except optional --csv output.

Joins inventory rows that have a user-set finish and a storage_location to their
FRONT-scan image (via scan_preview_index), derives the card's candidate finishes
from the identified card stored in the session (falling back to the full
Normal/Reverse Holo/Holo triple when the card can't be resolved), runs the CV
estimator on each, and reports:
  - 3x3 confusion matrix (label x estimate) over Normal / Reverse Holo / Holo
  - Reverse-Holo recall, highlighted (the hardest, most valuable class)
  - per-class distributions of body_foil / artwork_foil (to tune body_foil_high
    and decision_margin)
  - flag frequencies

Segmented by image source because ENHANCED previews went through normalize_scan,
which applies a 1.10 SATURATION BOOST (preprocessing._SATURATION_BOOST) that
inflates every foil metric — raw scans from the watcher's _processed/ folders
are the trustworthy segment.

LABEL NOISE: "Normal" is the polluted default — listings default to Normal and
many were never deliberately set, while Reverse Holo / Holo were usually
deliberate. Judge the estimator primarily on Reverse-Holo / Holo recall and on
how cleanly the foiled classes separate from the (noisy) Normal mass.

Usage:
    .venv/bin/python scripts/calibrate_finish_estimator.py [--limit N]
        [--watch-dir DIR ...] [--csv PATH] [--enhanced-ok] [--triple]
"""

from __future__ import annotations

import argparse
import base64
import binascii
import io
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from PIL import Image

import app.db.inventory_db  # noqa: F401  (resolves settings_db circular import)
from app.config import DATA_DIR
from app.models.card import Card
from app.services import scan_preview_index
from app.services.finish_estimation import estimate_finish, get_available_finishes

FINISHES = ["Normal", "Reverse Holo", "Holo"]
_FINISH_INDEX = {c: i for i, c in enumerate(FINISHES)}
_TRIPLE = list(FINISHES)


def bucket_finish(finish: str | None) -> str | None:
    """Collapse any inventory finish to one of the three estimator classes."""
    if not finish:
        return None
    if finish in _FINISH_INDEX:
        return finish
    if finish.endswith("Reverse Holo"):
        return "Reverse Holo"
    if finish.endswith("Normal"):
        return "Normal"
    if finish.endswith("Holo"):
        return "Holo"
    return None


def load_labeled_slots(limit: int | None) -> list[tuple[str, str]]:
    """(storage_location, bucketed_finish) for inventory rows with a finish,
    deduplicated by slot (latest row wins)."""
    path = DATA_DIR / "inventory.db"
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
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
    slots: list[tuple[str, str]] = []
    for r in rows:
        bucket = bucket_finish(r["finish"])
        if bucket is not None:
            slots.append((r["storage_location"], bucket))
    return slots[:limit] if limit else slots


def candidates_for_slot(location: str) -> list[str] | None:
    """Candidate finishes from the identified card stored in the session, or None.

    Reads ``$.result.top_match.card`` for the slot's session card and runs the
    same get_available_finishes the UI uses. None when the card can't be
    resolved (caller falls back to the full triple)."""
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
        return get_available_finishes(Card.model_validate(json.loads(row[0])))
    except Exception:
        return None


def _decode_data_uri(value: str) -> Image.Image | None:
    try:
        _header, payload = value.split(",", 1)
        raw = base64.b64decode(payload)
        return Image.open(io.BytesIO(raw)).convert("RGB")
    except (ValueError, binascii.Error, OSError):
        return None


def resolve_front_image(preview: str, watch_dirs: list[Path]) -> tuple[Image.Image, str] | None:
    """Resolve a front-preview value to (image, source) where source is
    'raw' | 'enhanced' | 'data_uri'. Prefers raw _processed scanner files."""
    if preview.startswith("data:"):
        img = _decode_data_uri(preview)
        return (img, "data_uri") if img is not None else None

    # /uploads/watcher/{prefix}/{subfolder}/{name}
    parts = Path(preview).parts
    if len(parts) < 4 or "watcher" not in parts:
        return None
    widx = parts.index("watcher")
    try:
        subfolder = parts[widx + 2]
        name = parts[widx + 3]
    except IndexError:
        return None

    for wd in watch_dirs:
        raw_path = wd.expanduser() / subfolder / "_processed" / name
        if raw_path.is_file():
            try:
                return Image.open(raw_path).convert("RGB"), "raw"
            except OSError:
                pass

    enhanced = DATA_DIR / preview.lstrip("/")
    if enhanced.is_file():
        try:
            return Image.open(enhanced).convert("RGB"), "enhanced"
        except OSError:
            return None
    return None


def _default_watch_dirs() -> list[Path]:
    settings_path = DATA_DIR / "watcher_settings.json"
    dirs: list[Path] = []
    try:
        cfg = json.loads(settings_path.read_text())
        for w in cfg.get("watchers", []):
            d = w.get("directory")
            if d:
                dirs.append(Path(d))
    except (OSError, json.JSONDecodeError):
        pass
    return dirs


def _print_confusion(rows: list[dict], title: str) -> None:
    print(f"\n=== {title} (n={len(rows)}) ===")
    if not rows:
        return
    matrix: dict[tuple[str, str], int] = Counter((r["label"], r["estimate"]) for r in rows)
    header = "label\\est " + " ".join(f"{c:>12}" for c in FINISHES)
    print(header)
    for lab in FINISHES:
        line = f"{lab:>9} " + " ".join(f"{matrix.get((lab, est), 0):>12}" for est in FINISHES)
        print(line)
    exact = sum(1 for r in rows if r["label"] == r["estimate"]) / len(rows)
    print(f"exact accuracy: {exact:.1%}")

    for cls in ("Reverse Holo", "Holo"):
        labelled = [r for r in rows if r["label"] == cls]
        if labelled:
            recall = sum(1 for r in labelled if r["estimate"] == cls) / len(labelled)
            marker = "  <-- key metric" if cls == "Reverse Holo" else ""
            print(f"{cls} recall: {recall:.1%}  (n={len(labelled)}){marker}")

    print("\nper-class foil metrics (median body_foil / artwork_foil):")
    by_label: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for r in rows:
        by_label[r["label"]].append((r["body_foil"], r["artwork_foil"]))
    for lab in FINISHES:
        vals = by_label.get(lab, [])
        if not vals:
            continue
        bodies = sorted(v[0] for v in vals)
        arts = sorted(v[1] for v in vals)
        print(f"  {lab:>12}: body={median(bodies):.3f}  art={median(arts):.3f}  n={len(vals)}")

    flags = Counter(f for r in rows for f in r["flags"])
    if flags:
        print("flag frequencies:", dict(flags))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=None, help="max labeled slots to process")
    ap.add_argument(
        "--watch-dir",
        action="append",
        default=None,
        help="watched scan dir (repeatable); defaults from watcher_settings.json",
    )
    ap.add_argument("--csv", type=Path, default=None, help="write per-card results to CSV")
    ap.add_argument(
        "--enhanced-ok",
        action="store_true",
        help="include enhanced/data-uri images in the metrics summary (default: raw only)",
    )
    ap.add_argument(
        "--triple",
        action="store_true",
        help="force the full Normal/Reverse Holo/Holo candidate set for every card "
        "(measures raw CV separability, ignoring per-card rarity gating)",
    )
    ap.add_argument(
        "--min-size",
        type=int,
        default=300,
        help="skip images whose smaller dimension is below this (data-URI thumbnails "
        "are ~150px and too small for reliable foil metrics)",
    )
    args = ap.parse_args()

    watch_dirs = [Path(d) for d in args.watch_dir] if args.watch_dir else _default_watch_dirs()
    print(f"watch dirs: {[str(d) for d in watch_dirs]}")

    slots = load_labeled_slots(args.limit)
    print(f"labeled inventory slots: {len(slots)}")

    rows: list[dict] = []
    misses: Counter = Counter()
    fallback_triple = 0
    for location, finish in slots:
        preview = scan_preview_index.get_preview(location, "front")
        if not preview:
            misses["no_front_preview"] += 1
            continue
        resolved = resolve_front_image(preview, watch_dirs)
        if resolved is None:
            misses["image_unresolvable"] += 1
            continue
        img, source = resolved
        if min(img.size) < args.min_size:
            misses["too_small"] += 1
            continue

        if args.triple:
            candidates = _TRIPLE
        else:
            candidates = candidates_for_slot(location)
            if candidates is None or len(candidates) < 2:
                candidates = _TRIPLE
                fallback_triple += 1

        est = estimate_finish(img, candidates)
        if est is None:
            misses["estimator_none"] += 1
            continue
        rows.append(
            {
                "location": location,
                "label": finish,
                "estimate": est.finish,
                "confidence": est.confidence,
                "body_foil": est.metrics.body_foil,
                "artwork_foil": est.metrics.artwork_foil,
                "flags": est.flags,
                "source": source,
            }
        )

    print(f"\nprocessed: {len(rows)}   skipped: {dict(misses)}")
    if not args.triple:
        print(f"slots that fell back to the full triple (card unresolved/singleton): {fallback_triple}")
    label_counts = Counter(r["label"] for r in rows)
    print(f"label distribution: {dict(label_counts)}")
    print('\nNOTE: "Normal" labels are noisy (listing default, often never set);')
    print("Reverse Holo / Holo labels were usually deliberate — trust foiled-class recall most.")

    raw_rows = [r for r in rows if r["source"] == "raw"]
    other_rows = [r for r in rows if r["source"] != "raw"]
    _print_confusion(raw_rows, "RAW scans (trustworthy)")
    _print_confusion(
        other_rows,
        "ENHANCED/data-uri previews (indicative only — normalize_scan's 1.10 saturation boost inflates foil metrics)",
    )
    if other_rows:
        print(
            "\nWARNING: enhanced previews carry preprocessing._SATURATION_BOOST=1.10, "
            "which lifts saturation-weighted hue dispersion and specular fractions — "
            "expect foil scores biased high on those rows. Calibrate thresholds on RAW rows."
        )

    if args.csv and rows:
        import csv

        with args.csv.open("w", newline="") as f:
            w = csv.DictWriter(
                f,
                fieldnames=[
                    "location",
                    "label",
                    "estimate",
                    "confidence",
                    "body_foil",
                    "artwork_foil",
                    "flags",
                    "source",
                ],
            )
            w.writeheader()
            for r in rows:
                w.writerow({**r, "flags": ";".join(r["flags"])})
        print(f"wrote {len(rows)} rows to {args.csv}")


if __name__ == "__main__":
    main()
