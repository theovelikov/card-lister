#!/usr/bin/env python3
"""Train the watermark-shape classifier (ball / energy_glyph / letter_r).

Reads the labeled dataset from scripts/build_finish_pattern_dataset.py, keeps
rows whose finish implies a giant-watermark pattern AND whose scan actually
detects one (family gate — filters PRE/BB-WF ball rows whose etch has no
watermark), extracts the canonical lift crop, computes cv2-HOG features, and
fits one L2-normalized centroid per class. Reports holdout accuracy and the
abstain behaviour at the module's margin threshold, then writes
``data/watermark_shape_model.npz`` (unless --dry-run).

Only writes the model file; all DB access is read-only.

Usage:
    .venv/bin/python scripts/train_watermark_shape.py [--dataset CSV]
        [--holdout FRac] [--dry-run] [--limit N]
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import numpy as np
from PIL import Image

import app.db.inventory_db  # noqa: F401
from app.config import DATA_DIR
from app.services.finish_estimation import DEFAULT_THRESHOLDS as FINISH_THRESHOLDS
from app.services.finish_estimation import _isolate_card, _region
from app.services.pattern_estimation import (
    DEFAULT_THRESHOLDS,
    _hog_features,
    analyze_pattern,
    watermark_shape_crop,
)


# finish label -> shape class
def label_to_class(finish: str) -> str | None:
    if finish == "Energy Symbol Reverse Holo":
        return "energy_glyph"
    if finish == "Team Rocket Reverse Holo":
        return "letter_r"
    if "Ball" in finish:
        return "ball"
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dataset", type=Path, default=BACKEND_DIR / "data" / "finish_pattern_dataset.csv")
    ap.add_argument("--holdout", type=float, default=0.2)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()

    rows = [r for r in csv.DictReader(args.dataset.open()) if label_to_class(r["finish"])]
    if args.limit:
        rows = rows[: args.limit]
    print(f"candidate rows: {len(rows)}  ({Counter(label_to_class(r['finish']) for r in rows)})")

    feats_by_class: dict[str, list[np.ndarray]] = defaultdict(list)
    skipped = Counter()
    for i, r in enumerate(rows):
        cls = label_to_class(r["finish"])
        img_path = Path(r["raw_scan_path"] or r["preview_path"])
        try:
            img = Image.open(img_path).convert("RGB")
        except OSError:
            skipped["unreadable"] += 1
            continue
        res = analyze_pattern(img)
        if res is None or res.family != "giant_watermark":
            # PRE / BB-WF ball rows have no giant watermark — correct to skip.
            skipped[f"family_{res.family if res else 'none-result'}"] += 1
            continue
        iso = _isolate_card(img, FINISH_THRESHOLDS)
        if iso is None:
            skipped["no_card"] += 1
            continue
        body = _region(iso[0], DEFAULT_THRESHOLDS.body_region)
        crop = watermark_shape_crop(body, DEFAULT_THRESHOLDS)
        if crop is None:
            skipped["no_crop"] += 1
            continue
        f = _hog_features(crop)
        feats_by_class[cls].append(f / max(float(np.linalg.norm(f)), 1e-9))
        if (i + 1) % 200 == 0:
            print(f"  {i + 1}/{len(rows)}", flush=True)

    print("skipped:", dict(skipped))
    print("usable:", {c: len(v) for c, v in feats_by_class.items()})
    classes = sorted(feats_by_class)
    if len(classes) < 2:
        print("not enough classes to train; aborting")
        sys.exit(1)

    rng = np.random.default_rng(42)
    train, hold = {}, {}
    for c in classes:
        feats = feats_by_class[c]
        idx = rng.permutation(len(feats))
        n_hold = max(1, int(args.holdout * len(feats)))
        hold[c] = [feats[i] for i in idx[:n_hold]]
        train[c] = [feats[i] for i in idx[n_hold:]]

    centroids = np.stack([np.mean(train[c], axis=0) for c in classes])
    centroids = centroids / np.maximum(np.linalg.norm(centroids, axis=1, keepdims=True), 1e-9)

    # Holdout evaluation with the module's abstain margin.
    margin_min = DEFAULT_THRESHOLDS.shape_margin_min
    correct = wrong = abstain = 0
    confusion: Counter = Counter()
    for c in classes:
        for f in hold[c]:
            sims = centroids @ f
            order = np.argsort(sims)[::-1]
            margin = float(sims[order[0]] - sims[order[1]])
            pred = classes[int(order[0])]
            if margin < margin_min:
                abstain += 1
                continue
            confusion[(c, pred)] += 1
            if pred == c:
                correct += 1
            else:
                wrong += 1
    total = correct + wrong + abstain
    print(f"\nholdout: n={total}  correct={correct}  wrong={wrong}  abstain={abstain}")
    if correct + wrong:
        print(
            f"decided accuracy: {100.0 * correct / (correct + wrong):.1f}%  (abstain rate {100.0 * abstain / total:.1f}%)"
        )
    for (true, pred), n in sorted(confusion.items()):
        marker = "" if true == pred else "   <-- WRONG"
        print(f"  {true:14s} -> {pred:14s} {n}{marker}")

    if args.dry_run:
        print("\n--dry-run: model NOT written")
        return
    out = DATA_DIR / "watermark_shape_model.npz"
    np.savez(out, classes=np.array(classes), centroids=centroids.astype(np.float32))
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()
