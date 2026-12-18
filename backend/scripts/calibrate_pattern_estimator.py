#!/usr/bin/env python3
"""Calibrate/validate the pattern estimator against the labeled dataset.

READ-ONLY (writes only optional --csv). Runs ``analyze_pattern`` over the
dataset from scripts/build_finish_pattern_dataset.py and reports a
finish-label x detected-family confusion, per-family precision proxies, and
shape-classifier agreement for watermark rows.

Pattern finishes are always evaluated; base finishes (Reverse/Holo/Normal)
are sampled (--base-sample) as the false-positive control group. Rows with a
surviving raw scan are segmented separately (enhanced previews inflate foil
metrics; raw is the trustworthy segment).

Usage:
    .venv/bin/python scripts/calibrate_pattern_estimator.py [--dataset CSV]
        [--base-sample N] [--limit N] [--csv PATH]
"""

from __future__ import annotations

import argparse
import csv
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from PIL import Image

import app.db.inventory_db  # noqa: F401
from app.services.pattern_estimation import analyze_pattern

BASE_FINISHES = {"Normal", "Holo", "Reverse Holo"}

# What the detector SHOULD say per finish label, given the research findings.
# (values are acceptable families; None entries mean "no single expectation")
EXPECTED = {
    "Energy Symbol Reverse Holo": {"giant_watermark"},
    "Team Rocket Reverse Holo": {"giant_watermark"},
    "Love Ball Reverse Holo": {"giant_watermark"},
    "Friend Ball Reverse Holo": {"giant_watermark"},
    "Quick Ball Reverse Holo": {"giant_watermark"},
    "Dusk Ball Reverse Holo": {"giant_watermark"},
    "Poke Ball Reverse Holo": {"giant_watermark"},  # ASC-era rows; JP-mirror rows differ
    "Cosmos Holo": {"speckle"},
    "Cracked Ice Holo": {"facet"},
    # Poke/Master Ball Holo spans PRE (etch, undetectable) and BB/WF (tiled):
    "Poke Ball Holo": {"tiled", "whole_card_etch", "none", "giant_watermark"},
    "Master Ball Holo": {"tiled", "whole_card_etch", "none"},
}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dataset", type=Path, default=BACKEND_DIR / "data" / "finish_pattern_dataset.csv")
    ap.add_argument("--base-sample", type=int, default=1500)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--csv", type=Path, default=None)
    args = ap.parse_args()

    rows = list(csv.DictReader(args.dataset.open()))
    pattern_rows = [r for r in rows if r["finish"] not in BASE_FINISHES and r["finish"] in EXPECTED]
    base_rows = [r for r in rows if r["finish"] in BASE_FINISHES]
    random.seed(42)
    base_rows = random.sample(base_rows, min(args.base_sample, len(base_rows)))
    work = pattern_rows + base_rows
    if args.limit:
        work = work[: args.limit]
    print(f"evaluating: {len(pattern_rows)} pattern rows + {len(base_rows)} base-control rows")

    confusion: dict[str, Counter] = defaultdict(Counter)
    shape_agree: Counter = Counter()
    out_rows = []
    for i, r in enumerate(work):
        img_path = Path(r["raw_scan_path"] or r["preview_path"])
        try:
            img = Image.open(img_path).convert("RGB")
        except OSError:
            continue
        res = analyze_pattern(img)
        family = res.family if res else "NONE_RESULT"
        shape = res.watermark_shape if res else None
        confusion[r["finish"]][family] += 1
        if family == "giant_watermark":
            expected_shape = (
                "energy_glyph"
                if r["finish"] == "Energy Symbol Reverse Holo"
                else "letter_r"
                if r["finish"] == "Team Rocket Reverse Holo"
                else "ball"
                if "Ball" in r["finish"]
                else None
            )
            if expected_shape:
                if shape is None:
                    shape_agree["abstain"] += 1
                elif shape == expected_shape:
                    shape_agree["agree"] += 1
                else:
                    shape_agree["disagree"] += 1
        out_rows.append({**r, "family": family, "shape": shape or ""})
        if (i + 1) % 250 == 0:
            print(f"  {i + 1}/{len(work)}", flush=True)

    print("\n=== finish label x detected family ===")
    for finish in sorted(confusion, key=lambda f: (f in BASE_FINISHES, f)):
        counts = confusion[finish]
        total = sum(counts.values())
        top = ", ".join(f"{fam}={n}" for fam, n in counts.most_common(5))
        exp = EXPECTED.get(finish)
        hit = sum(n for fam, n in counts.items() if exp and fam in exp)
        exp_str = f"  expected-hit {hit}/{total}" if exp else ""
        print(f"{finish:28s} n={total:5d}  {top}{exp_str}")

    print("\n=== base-finish false-positive control ===")
    for finish in sorted(BASE_FINISHES & set(confusion)):
        counts = confusion[finish]
        total = sum(counts.values())
        fp = (
            total
            - counts.get("none", 0)
            - counts.get("NONE_RESULT", 0)
            - counts.get("sv_mosaic", 0)
            - counts.get("whole_card_etch", 0)
        )
        print(f"{finish:28s} n={total:5d}  motif-FP={fp} ({100.0 * fp / max(1, total):.1f}%)  {dict(counts)}")

    print(f"\n=== watermark shape (model) ===\n{dict(shape_agree)}")

    if args.csv and out_rows:
        with args.csv.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
            w.writeheader()
            w.writerows(out_rows)
        print(f"wrote {len(out_rows)} rows to {args.csv}")


if __name__ == "__main__":
    main()
