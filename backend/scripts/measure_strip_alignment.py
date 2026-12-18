#!/usr/bin/env python3
"""Measure how far apart the identity strip's two panes actually point.

The strip magnifies the same fraction of the card face in a scan and in its
catalog image. Whether that lands on the same printing is not something to judge
by eye at 3x on a handful of cards, so this measures it over the stored corpus:
warp both images into a common card box, then read the offset of matching
regions with phase correlation on Hanning-windowed z-normalised patches.

Two columns per region:
  RAW  -- the quad-only alignment (what the strip does without a correction)
  ECC  -- after `align_scan_to_catalog`'s per-card affine

Ground truth comes from identification, not from this measurement: only pairs
whose phash distance and confidence make a wrong match implausible are sampled.
`--mismatch` deliberately pairs each scan with another card's image, so the
guards can be judged on what they reject as well as what they pass.

Usage (from backend/):
    .venv/bin/python scripts/measure_strip_alignment.py --limit 120
    .venv/bin/python scripts/measure_strip_alignment.py --limit 120 --mismatch
"""

from __future__ import annotations

import argparse
import json
import random
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from PIL import Image

from app.routers.card_images import resolve_card_image_path
from app.services.card_alignment import BOX_H, BOX_W, align_scan_to_catalog, to_card_box
from app.services.preprocessing import card_quad_fractions

SESSION_DB = BACKEND_DIR / "data" / "session_store.db"
UPLOAD_ROOT = BACKEND_DIR / "data"

# Fractions of the card face. "identity" is the band the strip aims at by
# default; the other two are there to prove the fit does not buy that band's
# accuracy with the rest of the card's, which is what would break panning.
REGIONS: dict[str, tuple[float, float, float, float]] = {
    "identity": (0.00, 0.88, 0.45, 1.00),
    "title": (0.05, 0.03, 0.75, 0.13),
    "art": (0.10, 0.15, 0.90, 0.55),
}

# Below this, phase correlation is reporting noise rather than an offset.
_MIN_RESPONSE = 0.15

# How far down the sample list --mismatch reaches for a wrong image. Coprime
# with nothing in particular; it just must not be 0.
_MISMATCH_STRIDE = 13


@dataclass(frozen=True)
class Sample:
    session_id: str
    index: int
    scan: Path
    catalog: Path
    card_id: str


def collect_samples(limit: int, seed: int, max_distance: int, min_confidence: float) -> tuple[list[Sample], dict]:
    """Session cards whose match is trustworthy, with both images already on disk."""
    conn = sqlite3.connect(f"file:{SESSION_DB}?mode=ro", uri=True)
    samples: list[Sample] = []
    skipped = {"weak_match": 0, "no_server_scan": 0, "catalog_not_cached": 0}
    try:
        for session_id, data in conn.execute("SELECT id, data FROM session_store"):
            try:
                cards = (json.loads(data) or {}).get("cards") or []
            except (json.JSONDecodeError, TypeError):
                continue
            for i, entry in enumerate(cards):
                top = (entry.get("result") or {}).get("top_match") or {}
                card = top.get("card") or {}
                if not card:
                    continue
                if (top.get("phash_distance") or 99) > max_distance or (top.get("confidence") or 0) < min_confidence:
                    skipped["weak_match"] += 1
                    continue
                # Older sessions inline the scan as a data: URI instead of a path.
                preview = entry.get("preview") or ""
                scan = UPLOAD_ROOT / preview.lstrip("/")
                if not preview.startswith("/uploads/") or not scan.is_file():
                    skipped["no_server_scan"] += 1
                    continue
                # Never download here: the point is to measure, not to warm a
                # few thousand images off someone else's CDN.
                catalog = resolve_card_image_path(card.get("image_url_large") or "", download=False)
                if catalog is None:
                    skipped["catalog_not_cached"] += 1
                    continue
                samples.append(Sample(session_id, i + 1, scan, catalog, card.get("id", "")))
    finally:
        conn.close()

    random.Random(seed).shuffle(samples)
    return samples[:limit], skipped


def _patch(box: np.ndarray, region: tuple[float, float, float, float]) -> np.ndarray:
    x0, y0, x1, y1 = region
    crop = box[int(y0 * BOX_H) : int(y1 * BOX_H), int(x0 * BOX_W) : int(x1 * BOX_W)]
    grey = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.float64)
    std = grey.std()
    return (grey - grey.mean()) / (std if std > 1e-6 else 1.0)


def region_offset(scan_box: np.ndarray, catalog_box: np.ndarray, region: tuple) -> tuple[float, float] | None:
    """Offset between the same region of two card boxes, as a fraction of the card."""
    a, b = _patch(scan_box, region), _patch(catalog_box, region)
    window = cv2.createHanningWindow((a.shape[1], a.shape[0]), cv2.CV_64F)
    (dx, dy), response = cv2.phaseCorrelate(a, b, window)
    if response < _MIN_RESPONSE:
        return None
    return dx / BOX_W, dy / BOX_H


def _pixel_affine(alignment) -> np.ndarray:
    """The alignment as a pixel-space matrix on the card box."""
    rows = np.array(alignment.as_rows(), dtype=np.float64)
    n_inv, n = np.diag([BOX_W, BOX_H]), np.diag([1.0 / BOX_W, 1.0 / BOX_H])
    return np.hstack([n_inv @ rows[:, :2] @ n, (n_inv @ rows[:, 2]).reshape(2, 1)])


def _percentiles(values: list[float]) -> tuple[float, float]:
    if not values:
        return float("nan"), float("nan")
    arr = np.abs(np.array(values)) * 100
    return float(np.median(arr)), float(np.percentile(arr, 90))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=120, help="pairs to sample")
    parser.add_argument("--seed", type=int, default=20260816)
    parser.add_argument("--max-distance", type=int, default=6)
    parser.add_argument("--min-confidence", type=float, default=85.0)
    parser.add_argument("--mismatch", action="store_true", help="pair each scan with another card's image")
    args = parser.parse_args()

    samples, skipped = collect_samples(args.limit, args.seed, args.max_distance, args.min_confidence)
    if not samples:
        print("no samples matched the ground-truth filters", file=sys.stderr)
        return 1
    print(f"corpus: {len(samples)} pairs (skipped {skipped})")
    if args.mismatch:
        print(f"MISMATCH mode: scan i vs catalog i+{_MISMATCH_STRIDE}\n")
    else:
        print()

    raw: dict[str, list[tuple[float, float]]] = {name: [] for name in REGIONS}
    ecc: dict[str, list[tuple[float, float]]] = {name: [] for name in REGIONS}
    timings: list[float] = []
    accepted = 0
    rejected = 0

    for i, sample in enumerate(samples):
        catalog_path = samples[(i + _MISMATCH_STRIDE) % len(samples)].catalog if args.mismatch else sample.catalog
        try:
            with Image.open(sample.scan) as f:
                scan = f.convert("RGB")
            with Image.open(catalog_path) as f:
                catalog = f.convert("RGB")
        except Exception as exc:  # unreadable file — not what is under test
            print(f"  skip {sample.session_id}#{sample.index}: {exc}", file=sys.stderr)
            continue

        quad = card_quad_fractions(scan)
        scan_box = to_card_box(scan, quad)
        catalog_box = to_card_box(catalog, None)

        started = time.perf_counter()
        alignment = align_scan_to_catalog(scan, catalog, scan_quad=quad)
        timings.append((time.perf_counter() - started) * 1000)

        if alignment is None:
            rejected += 1
            # An unaccepted fit leaves the pane exactly where RAW put it, so it
            # belongs in the ECC column at its uncorrected value.
            corrected = catalog_box
        else:
            accepted += 1
            corrected = cv2.warpAffine(catalog_box, _pixel_affine(alignment), (BOX_W, BOX_H))

        for name, region in REGIONS.items():
            offset = region_offset(scan_box, catalog_box, region)
            if offset is not None:
                raw[name].append(offset)
            after = region_offset(scan_box, corrected, region)
            if after is not None:
                ecc[name].append(after)

    print(f"{'region':<10} {'RAW |dx|':>9} {'RAW |dy|':>9} {'ECC |dx|':>9} {'ECC |dy|':>9}   (median / p90, % of card)")
    for name in REGIONS:
        rows = []
        for series in (raw[name], ecc[name]):
            dx_med, dx_p90 = _percentiles([d[0] for d in series])
            dy_med, dy_p90 = _percentiles([d[1] for d in series])
            rows += [f"{dx_med:.2f}/{dx_p90:.2f}", f"{dy_med:.2f}/{dy_p90:.2f}"]
        print(f"{name:<10} {rows[0]:>9} {rows[1]:>9} {rows[2]:>9} {rows[3]:>9}   n={len(ecc[name])}")

    total = accepted + rejected
    print(f"\naccepted {accepted}/{total} fits, rejected {rejected}")
    if timings:
        print(f"align_scan_to_catalog: median {np.median(timings):.1f}ms, p95 {np.percentile(timings, 95):.1f}ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
