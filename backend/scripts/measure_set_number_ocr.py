#!/usr/bin/env python3
"""A/B harness for the collector-line ("037/217") OCR crop geometry.

`_extract_set_number` runs on every scan, so its crop constants must not be retuned by
eye. This measures a candidate geometry against the current one over a corpus of stored
scans whose ground truth is known *independently of OCR*: session cards whose phash match
is close enough that the identification cannot plausibly be wrong (low distance, high
confidence, and no same-name candidate from another set in the alternatives).

For each sampled scan it reports how often the OCR'd number and total both equal the
matched card's real values, plus the per-scan diffs, so a candidate can only be adopted
when it is strictly better -- no previously-correct read may regress.

Usage (from backend/):
    .venv/bin/python scripts/measure_set_number_ocr.py --limit 300
    .venv/bin/python scripts/measure_set_number_ocr.py --limit 300 --variant wide-first
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from PIL import Image

from app.services import ocr as ocr_mod
from app.services.preprocessing import extract_card_from_scan

SESSION_DB = BACKEND_DIR / "data" / "session_store.db"
UPLOAD_ROOT = BACKEND_DIR / "data"

# Candidate geometries. "baseline" must stay first so it is always the comparison point.
VARIANTS: dict[str, dict] = {
    "baseline": {},
    "wide-first": {"SET_NUMBER_WIDE_ORDER": (True, False)},
    "no-top-trim": {"SET_NUMBER_TOP_TRIM": 0.0},
    "half-top-trim": {"SET_NUMBER_TOP_TRIM": 0.12},
    "wider-left": {"SET_NUMBER_LEFT_TRIM": 0.30},
    "wide-first+no-trim": {"SET_NUMBER_WIDE_ORDER": (True, False), "SET_NUMBER_TOP_TRIM": 0.0},
    # Turns the shipped untrimmed retry off, so "fixed" counts what it recovers and
    # "broken" proves it displaces nothing. Read its columns inverted: it is the *old*
    # behaviour measured against the current one.
    "no-untrimmed-retry": {"SET_NUMBER_UNTRIMMED_RETRY": False},
}


@dataclass(frozen=True)
class Sample:
    session_id: str
    index: int
    image: Path
    card_id: str
    number: str
    total: str


def _digits(value: object) -> str:
    return re.sub(r"[^0-9]", "", str(value or ""))


def _normalize(value: object) -> str:
    d = _digits(value)
    return d.lstrip("0") or ("0" if d else "")


def collect_samples(limit: int, seed: int, max_distance: int, min_confidence: float) -> list[Sample]:
    """Sample session cards whose match is trustworthy without consulting OCR.

    Excludes any card with a same-name alternative from another set: those are exactly the
    identical-artwork clusters the collector line is meant to arbitrate, so phash alone is
    not independent ground truth for them.
    """
    conn = sqlite3.connect(f"file:{SESSION_DB}?mode=ro", uri=True)
    samples: list[Sample] = []
    try:
        for session_id, data in conn.execute("SELECT id, data FROM session_store"):
            try:
                cards = (json.loads(data) or {}).get("cards") or []
            except (json.JSONDecodeError, TypeError):
                continue
            for i, entry in enumerate(cards):
                result = entry.get("result") or {}
                top = result.get("top_match") or {}
                card = top.get("card") or {}
                if card.get("game") not in (None, "pokemon") or card.get("language") not in (None, "en"):
                    continue
                if (top.get("phash_distance") or 99) > max_distance:
                    continue
                if (top.get("confidence") or 0) < min_confidence:
                    continue
                number, total = _digits(card.get("number")), _digits(card.get("set_printed_total"))
                if not number or not total or len(total) < 2:
                    continue
                name = card.get("name")
                if any(
                    (a.get("card") or {}).get("name") == name
                    and (a.get("card") or {}).get("set_id") != card.get("set_id")
                    for a in (result.get("alternatives") or [])
                ):
                    continue
                # Older sessions inline the scan as a data: URI instead of a path.
                preview = entry.get("preview") or ""
                if not preview.startswith("/uploads/"):
                    continue
                path = UPLOAD_ROOT / preview.lstrip("/")
                if not path.is_file():
                    continue
                samples.append(Sample(session_id, i + 1, path, card.get("id", ""), number, total))
    finally:
        conn.close()

    random.Random(seed).shuffle(samples)
    return samples[:limit]


def read_pair(path: Path) -> tuple[str | None, str | None]:
    """Run the production collector-line OCR on one scan; returns (number, total)."""
    with Image.open(path) as img:
        card = extract_card_from_scan(img.convert("RGB"))
    raw = ocr_mod._extract_set_number(card)
    if not raw:
        return None, None
    if "/" in raw:
        head, _, tail = raw.partition("/")
        return head.strip() or None, tail.strip() or None
    return raw.strip() or None, None


def run_variant(name: str, samples: list[Sample]) -> dict[str, tuple[str | None, str | None]]:
    overrides = VARIANTS[name]
    saved = {attr: getattr(ocr_mod, attr) for attr in overrides}
    for attr, value in overrides.items():
        setattr(ocr_mod, attr, value)
    try:
        return {f"{s.session_id}#{s.index}": read_pair(s.image) for s in samples}
    finally:
        for attr, value in saved.items():
            setattr(ocr_mod, attr, value)


def score(sample: Sample, pair: tuple[str | None, str | None]) -> tuple[bool, bool]:
    number, total = pair
    return (
        _normalize(number) == _normalize(sample.number),
        _normalize(total) == _normalize(sample.total),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=200, help="scans to sample")
    parser.add_argument("--seed", type=int, default=20260814, help="sampling seed")
    parser.add_argument("--max-distance", type=int, default=6, help="max phash distance for trusted ground truth")
    parser.add_argument("--min-confidence", type=float, default=85.0)
    parser.add_argument(
        "--variant",
        action="append",
        choices=sorted(VARIANTS),
        help="candidate geometry to compare against baseline (repeatable; default: all)",
    )
    args = parser.parse_args()

    samples = collect_samples(args.limit, args.seed, args.max_distance, args.min_confidence)
    if not samples:
        print("no samples matched the ground-truth filters", file=sys.stderr)
        return 1
    print(f"corpus: {len(samples)} scans with independently-trusted matches\n")

    wanted = args.variant or [v for v in VARIANTS if v != "baseline"]
    by_key = {f"{s.session_id}#{s.index}": s for s in samples}

    base = run_variant("baseline", samples)
    base_scores = {k: score(by_key[k], v) for k, v in base.items()}
    base_both = sum(1 for n, t in base_scores.values() if n and t)
    print(f"{'variant':<16} {'both':>10} {'number':>10} {'total':>10} {'fixed':>7} {'broken':>7}")
    print(
        f"{'baseline':<16} {base_both:>4}/{len(samples):<5} "
        f"{sum(1 for n, _ in base_scores.values() if n):>10} "
        f"{sum(1 for _, t in base_scores.values() if t):>10} {'-':>7} {'-':>7}"
    )

    for name in wanted:
        got = run_variant(name, samples)
        scores = {k: score(by_key[k], v) for k, v in got.items()}
        both = sum(1 for n, t in scores.values() if n and t)
        fixed = [k for k in scores if all(scores[k]) and not all(base_scores[k])]
        broken = [k for k in scores if all(base_scores[k]) and not all(scores[k])]
        print(
            f"{name:<16} {both:>4}/{len(samples):<5} "
            f"{sum(1 for n, _ in scores.values() if n):>10} "
            f"{sum(1 for _, t in scores.values() if t):>10} {len(fixed):>7} {len(broken):>7}"
        )
        for key in broken:
            s = by_key[key]
            print(f"    REGRESSED {key} {s.card_id} want {s.number}/{s.total} got {base[key]} -> {got[key]}")
        for key in fixed[:10]:
            s = by_key[key]
            print(f"    fixed     {key} {s.card_id} want {s.number}/{s.total} got {base[key]} -> {got[key]}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
