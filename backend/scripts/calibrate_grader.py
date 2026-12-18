#!/usr/bin/env python3
"""Calibrate the regrade model's P(10) against recorded PSA resubmission outcomes.

READ-ONLY: opens inventory.db in read-only mode.

Loads ``regrade_candidates`` rows whose ``actual_grade`` the user has recorded
(bought, resubmitted, came back), and compares the predicted ``p10`` with the
outcome (10 or not):
  - Brier score (and the no-skill baseline: always predicting the base rate)
  - calibration buckets: mean predicted p10 vs observed 10-rate per bucket
  - the ``regrade_base_rate`` that would have made the mean predicted p10
    match the observed 10-rate. Regrade p10 is linear in that rate, so the
    implied rate is ``current * observed_rate / mean_predicted``.

Usage:
    .venv/bin/python scripts/calibrate_grader.py [--db PATH]
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.config import DATA_DIR
from app.services.grader.grade import DEFAULT_THRESHOLDS

BUCKETS = (0.0, 0.05, 0.1, 0.2, 0.3, 0.5, 1.0001)


@dataclass(frozen=True)
class Outcome:
    item_id: str
    title: str
    p10: float
    got_10: bool


def load_outcomes(db_path: Path) -> list[Outcome]:
    """Candidates with both a predicted p10 and a recorded actual grade."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT item_id, title, p10, actual_grade FROM regrade_candidates "
            "WHERE actual_grade IS NOT NULL AND TRIM(actual_grade) != '' AND p10 IS NOT NULL"
        ).fetchall()
    except sqlite3.OperationalError:  # table not created yet (app not restarted since the grader shipped)
        return []
    finally:
        conn.close()
    return [
        Outcome(r["item_id"], r["title"] or "", float(r["p10"]), r["actual_grade"].strip() in {"10", "10.0"})
        for r in rows
    ]


def brier(outcomes: list[Outcome], predict: float | None = None) -> float:
    """Mean squared error of p10 (or a constant ``predict``) against the 0/1 outcome."""
    return sum(((o.p10 if predict is None else predict) - o.got_10) ** 2 for o in outcomes) / len(outcomes)


def report(outcomes: list[Outcome]) -> None:
    if not outcomes:
        print("No regrade candidates with a recorded actual_grade yet — nothing to calibrate.")
        print("Record outcomes via PATCH /api/grader/regrade-candidates/{item_id} {actual_grade}.")
        return

    n = len(outcomes)
    tens = sum(o.got_10 for o in outcomes)
    observed = tens / n
    mean_pred = sum(o.p10 for o in outcomes) / n
    print(f"Outcomes: {n}   came back 10: {tens} ({observed:.1%})   mean predicted p10: {mean_pred:.3f}")
    print(f"Brier score: {brier(outcomes):.4f}   (no-skill, always {observed:.3f}: {brier(outcomes, observed):.4f})")

    print("\nCalibration buckets")
    print(f"{'p10 range':>14} {'n':>4} {'mean pred':>10} {'observed':>9}")
    for lo, hi in pairwise(BUCKETS):
        bucket = [o for o in outcomes if lo <= o.p10 < hi]
        if not bucket:
            continue
        pred = sum(o.p10 for o in bucket) / len(bucket)
        obs = sum(o.got_10 for o in bucket) / len(bucket)
        print(f"{f'{lo:.2f}-{min(hi, 1.0):.2f}':>14} {len(bucket):>4} {pred:>10.3f} {obs:>9.1%}")

    current = DEFAULT_THRESHOLDS.regrade_base_rate
    print(f"\nregrade_base_rate: current {current:.3f}", end="")
    if mean_pred > 0:
        print(f", implied {current * observed / mean_pred:.3f} (matches mean predicted p10 to the observed rate)")
    else:
        print(", implied rate undefined (every predicted p10 is 0)")
    if n < 20:
        print(f"Only {n} outcomes: treat the implied rate as a rough signal, not a setting.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=DATA_DIR / "inventory.db", help="inventory DB (opened read-only)")
    args = ap.parse_args()
    if not args.db.exists():
        print(f"No database at {args.db}")
        return
    report(load_outcomes(args.db))


if __name__ == "__main__":
    main()
