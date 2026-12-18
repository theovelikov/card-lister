#!/usr/bin/env python3
"""Audit inventory finish labels against what the pattern estimator sees.

READ-ONLY: never changes listings; writes only the report CSV. Runs the SAME
pattern-resolution path the live estimator uses (``_resolve_pattern`` over the
card's own candidate finishes) on every labeled listing with a front scan, and
reports rows where the scan CONFIDENTLY names a different finish than the
stored label. Abstentions are never flagged — only positive contradictions,
which in spot checks have overwhelmingly been genuine listing mislabels
(e.g. an ASC "Energy Symbol Reverse Holo" whose scan shows a Poke Ball
watermark).

Requires the dataset CSV from scripts/build_finish_pattern_dataset.py — re-run
that first for a fresh snapshot.

Usage:
    .venv/bin/python scripts/audit_finish_labels.py [--dataset CSV]
        [--out PATH] [--limit N]
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from PIL import Image

import app.db.inventory_db  # noqa: F401
from app.services.finish_estimation import _classify_candidates, _resolve_pattern

BASE_FINISHES = {"Normal", "Holo", "Reverse Holo"}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dataset", type=Path, default=BACKEND_DIR / "data" / "finish_pattern_dataset.csv")
    ap.add_argument("--out", type=Path, default=BACKEND_DIR / "data" / "finish_label_audit.csv")
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()

    rows = list(csv.DictReader(args.dataset.open()))
    # Only rows where a pattern decision is even possible: exotic candidates.
    work = [r for r in rows if any(c not in BASE_FINISHES for c in r["candidates"].split(";") if c)]
    if args.limit:
        work = work[: args.limit]
    print(f"auditable rows (exotic candidates): {len(work)} of {len(rows)}")

    flagged = []
    named_counter: Counter = Counter()
    for i, r in enumerate(work):
        img_path = Path(r["raw_scan_path"] or r["preview_path"])
        try:
            img = Image.open(img_path).convert("RGB")
        except OSError:
            continue
        candidates = [c for c in r["candidates"].split(";") if c]
        emittable, exotic_reverses = _classify_candidates(candidates)
        holo_exotics = [c for c in candidates if c not in emittable and c not in exotic_reverses]
        flags: list[str] = []
        named = _resolve_pattern(img, exotic_reverses, holo_exotics, flags)
        if named is None:
            named_counter["abstain"] += 1
        elif named == r["finish"]:
            named_counter["agree"] += 1
        else:
            named_counter["contradiction"] += 1
            flagged.append(
                {
                    "location": r["location"],
                    "card_name": r["card_name"],
                    "set_id": r["set_id"],
                    "label": r["finish"],
                    "label_raw": r["finish_raw"],
                    "scan_says": named,
                    "preview_path": r["preview_path"],
                }
            )
        if (i + 1) % 250 == 0:
            print(f"  {i + 1}/{len(work)}", flush=True)

    print(f"\nresults: {dict(named_counter)}")
    print(f"contradictions: {len(flagged)}")
    for f in flagged[:20]:
        print(
            f"  {f['location']:16s} {f['set_id']:10s} label={f['label']:30s} scan={f['scan_says']:30s} {f['card_name']}"
        )
    if len(flagged) > 20:
        print(f"  ... and {len(flagged) - 20} more")

    if flagged:
        with args.out.open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(flagged[0].keys()))
            w.writeheader()
            w.writerows(flagged)
        print(f"\nwrote {len(flagged)} contradictions to {args.out}")


if __name__ == "__main__":
    main()
