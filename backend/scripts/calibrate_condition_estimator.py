#!/usr/bin/env python3
"""Calibrate/validate the back-scan condition estimator against real labels.

READ-ONLY: opens inventory.db and session_store.db in read-only mode and
never writes anything except optional --csv output.

Joins inventory rows that have a user-set condition and a storage_location
to their back-scan image (via scan_preview_index), runs the CV estimator on
each, and reports:
  - 5x5 confusion matrix (label x estimate), exact and +-1-class accuracy
  - per-condition distributions of score / worst-edge ratio / corners_worn
  - flag frequencies
  - a grid-searched set of score cutoffs minimizing ordinal misclassification,
    printed as a ready-to-paste EstimatorThresholds(...) fragment

Results are segmented by image source because enhanced previews went through
normalize_scan (CLAHE/gamma) which inflates whitening ratios — raw scans from
the watcher's _processed/ folders are the trustworthy segment.

LABEL NOISE: "NM" labels are polluted — listings default to NM and many were
never deliberately reviewed, while LP/MP/HP/DMG labels required an explicit
override and are trustworthy. Judge the estimator primarily on sub-NM recall
and on how cleanly sub-NM classes separate from the (noisy) NM mass.

Usage:
    .venv/bin/python scripts/calibrate_condition_estimator.py [--limit N]
        [--watch-dir DIR ...] [--csv PATH] [--enhanced-ok]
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
from app.services import scan_preview_index
from app.services.condition_estimation import DEFAULT_THRESHOLDS, estimate_condition

CONDITIONS = ["NM", "LP", "MP", "HP", "DMG"]
_COND_INDEX = {c: i for i, c in enumerate(CONDITIONS)}


def load_labeled_slots(limit: int | None) -> list[tuple[str, str]]:
    """(storage_location, condition) for inventory rows with a known condition,
    deduplicated by slot (latest row wins)."""
    path = DATA_DIR / "inventory.db"
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT storage_location, condition, MAX(id) AS max_id
            FROM inventory
            WHERE storage_location IS NOT NULL AND storage_location != ''
              AND condition IN ('NM','LP','MP','HP','DMG')
            GROUP BY storage_location
            ORDER BY max_id DESC
            """
        ).fetchall()
    finally:
        conn.close()
    slots = [(r["storage_location"], r["condition"]) for r in rows]
    return slots[:limit] if limit else slots


def _decode_data_uri(value: str) -> Image.Image | None:
    try:
        _header, payload = value.split(",", 1)
        raw = base64.b64decode(payload)
        return Image.open(io.BytesIO(raw)).convert("RGB")
    except (ValueError, binascii.Error, OSError):
        return None


def resolve_back_image(preview: str, watch_dirs: list[Path]) -> tuple[Image.Image, str] | None:
    """Resolve a backPreview value to (image, source) where source is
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
    header = "label\\est " + " ".join(f"{c:>5}" for c in CONDITIONS)
    print(header)
    for lab in CONDITIONS:
        line = f"{lab:>9} " + " ".join(f"{matrix.get((lab, est), 0):>5}" for est in CONDITIONS)
        print(line)
    exact = sum(1 for r in rows if r["label"] == r["estimate"]) / len(rows)
    within1 = sum(1 for r in rows if abs(_COND_INDEX[r["label"]] - _COND_INDEX[r["estimate"]]) <= 1) / len(rows)
    print(f"exact accuracy: {exact:.1%}   +-1 class: {within1:.1%}")

    sub_nm = [r for r in rows if r["label"] != "NM"]
    if sub_nm:
        recall = sum(1 for r in sub_nm if r["estimate"] != "NM") / len(sub_nm)
        print(f"sub-NM detection recall (estimate < NM when label < NM): {recall:.1%}  (n={len(sub_nm)})")

    print("\nper-condition score distribution (median / p90):")
    by_label: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        by_label[r["label"]].append(r["score"])
    for lab in CONDITIONS:
        scores = sorted(by_label.get(lab, []))
        if not scores:
            continue
        p90 = scores[min(len(scores) - 1, int(0.9 * len(scores)))]
        print(f"  {lab:>3}: median={median(scores):6.2f}  p90={p90:6.2f}  n={len(scores)}")

    flags = Counter(f for r in rows for f in r["flags"])
    if flags:
        print("flag frequencies:", dict(flags))


def _grid_search_cutoffs(rows: list[dict]) -> tuple[float, float, float, float] | None:
    """Search cutoff quadruples over observed score quantiles, minimizing
    ordinal (distance-weighted) misclassification. Sub-NM labels weighted 3x
    (NM labels are noisy)."""
    if len(rows) < 30:
        return None
    scores = sorted(r["score"] for r in rows)
    qs = sorted({round(scores[int(q * (len(scores) - 1))], 2) for q in [i / 40 for i in range(1, 40)]})
    if len(qs) < 4:
        return None

    def cost(cuts: tuple[float, float, float, float]) -> float:
        total = 0.0
        for r in rows:
            s = r["score"]
            if s < cuts[0]:
                est = 0
            elif s < cuts[1]:
                est = 1
            elif s < cuts[2]:
                est = 2
            elif s < cuts[3]:
                est = 3
            else:
                est = 4
            lab = _COND_INDEX[r["label"]]
            weight = 3.0 if lab > 0 else 1.0
            total += weight * abs(est - lab)
        return total

    best: tuple[float, tuple[float, float, float, float]] | None = None
    for i, a in enumerate(qs):
        for j in range(i + 1, len(qs)):
            for k in range(j + 1, len(qs)):
                for m in range(k + 1, len(qs)):
                    cuts = (a, qs[j], qs[k], qs[m])
                    c = cost(cuts)
                    if best is None or c < best[0]:
                        best = (c, cuts)
    return best[1] if best else None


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
        help="include enhanced/data-uri images in the grid search (default: raw only)",
    )
    ap.add_argument(
        "--min-size",
        type=int,
        default=300,
        help="skip images whose smaller dimension is below this (data-URI thumbnails are ~150px and too small for reliable ratios)",
    )
    args = ap.parse_args()

    watch_dirs = [Path(d) for d in args.watch_dir] if args.watch_dir else _default_watch_dirs()
    print(f"watch dirs: {[str(d) for d in watch_dirs]}")

    slots = load_labeled_slots(args.limit)
    print(f"labeled inventory slots: {len(slots)}")

    rows: list[dict] = []
    misses = Counter()
    for location, condition in slots:
        preview = scan_preview_index.get_preview(location, "back")
        if not preview:
            misses["no_back_preview"] += 1
            continue
        resolved = resolve_back_image(preview, watch_dirs)
        if resolved is None:
            misses["image_unresolvable"] += 1
            continue
        img, source = resolved
        if min(img.size) < args.min_size:
            misses["too_small"] += 1
            continue
        est = estimate_condition(img)
        if est is None:
            misses["estimator_none"] += 1
            continue
        worst_edge = max(est.metrics.edge_whitening.values(), default=0.0)
        rows.append(
            {
                "location": location,
                "label": condition,
                "estimate": est.condition,
                "score": est.score,
                "worst_edge": worst_edge,
                "corners_worn": est.metrics.corners_worn,
                "flags": est.flags,
                "source": source,
            }
        )

    print(f"\nprocessed: {len(rows)}   skipped: {dict(misses)}")
    label_counts = Counter(r["label"] for r in rows)
    print(f"label distribution: {dict(label_counts)}")
    print("\nNOTE: NM labels are noisy (listing default, often never reviewed);")
    print("LP/MP/HP/DMG labels were deliberate overrides — trust sub-NM rows most.")

    raw_rows = [r for r in rows if r["source"] == "raw"]
    other_rows = [r for r in rows if r["source"] != "raw"]
    _print_confusion(raw_rows, "RAW scans (trustworthy)")
    _print_confusion(other_rows, "ENHANCED/data-uri previews (indicative only — normalize_scan inflates ratios)")

    search_rows = rows if args.enhanced_ok else raw_rows
    cuts = _grid_search_cutoffs(search_rows)
    if cuts:
        print(
            f"\nsuggested cutoffs from grid search over {'all' if args.enhanced_ok else 'raw'} rows (n={len(search_rows)}):"
        )
        print("  EstimatorThresholds(")
        print(f"      cutoff_lp={cuts[0]},")
        print(f"      cutoff_mp={cuts[1]},")
        print(f"      cutoff_hp={cuts[2]},")
        print(f"      cutoff_dmg={cuts[3]},")
        print("      # ... keep remaining fields at their current values")
        print("  )")
        print(
            f"current: lp={DEFAULT_THRESHOLDS.cutoff_lp} mp={DEFAULT_THRESHOLDS.cutoff_mp} hp={DEFAULT_THRESHOLDS.cutoff_hp} dmg={DEFAULT_THRESHOLDS.cutoff_dmg}"
        )
    else:
        print("\ntoo few rows for cutoff grid search (need >= 30 in the selected segment)")

    if args.csv and rows:
        import csv

        with args.csv.open("w", newline="") as f:
            w = csv.DictWriter(
                f,
                fieldnames=["location", "label", "estimate", "score", "worst_edge", "corners_worn", "flags", "source"],
            )
            w.writeheader()
            for r in rows:
                w.writerow({**r, "flags": ";".join(r["flags"])})
        print(f"wrote {len(rows)} rows to {args.csv}")


if __name__ == "__main__":
    main()
