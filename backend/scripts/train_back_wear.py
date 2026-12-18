#!/usr/bin/env python3
"""Train the learned back-wear model (data/back_wear_model.npz).

The geometric condition ladder (edge erosion, corner probes, deep percentile)
is structurally blind to the dominant real-world LP wear mode: LIGHT, BROAD
whitening of the blue border that leaves blue depth and corner blue intact (so
every geometric metric reads ~0) but mottles the border's brightness. No single
hand-metric separates it — but a 2-feature logistic on

    border_lstd   = mean over sides of L standard deviation in the border band
    scuff_median  = breadth-robust median of the four sides' scuff fractions

does, at cross-validated AUC ~0.86, holding ~0.90 on a held-out second scanner
batch. Features are pulled through the SAME service functions the estimator uses
at inference (``_border_lstd`` / ``_border_scuff``), so training and serving
cannot drift.

Labels come from each review session's ``listing.condition`` (the user's grades;
NM = clean, anything else = worn) — snapshot them with
``--dump-labels`` for reproducibility. Backs are resolved from the raw
``_processed`` scans cached under ``data/raw_cache/<box>-raw`` (basename join,
or front-number + 1 when the back preview is an inline data URI).

Usage:
    .venv/bin/python scripts/train_back_wear.py \
        --session watcher-w1-box1-28:data/raw_cache/box1-28-raw \
        --session watcher-w1-box5-27:data/raw_cache/box5-27-raw \
        [--threshold 0.6] [--dump-labels data/back_wear_labels.json]
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
from PIL import Image

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import app.db.inventory_db  # noqa: F401  (resolves settings_db circular import)
from app.services import condition_estimation as ce

TH = ce.DEFAULT_THRESHOLDS
DB_PATH = BACKEND_DIR / "data" / "session_store.db"
MODEL_PATH = BACKEND_DIR / "data" / "back_wear_model.npz"


def _resolve_back(card: dict, raw_dir: Path, front_names: set[str]) -> Path | None:
    """Raw back scan for a card: its backPreview basename, or (for old sessions
    whose backPreview is a data URI) the front's scan number + 1 — but never a
    file that is some other card's front."""
    bp = card.get("backPreview") or ""
    if bp and not bp.startswith("data:"):
        p = raw_dir / Path(bp).name
        if p.is_file():
            return p
    fp = card.get("preview") or ""
    if not fp or fp.startswith("data:"):
        return None
    stem = Path(fp).stem
    prefix, _, num = stem.rpartition("_")
    if not num.isdigit():
        return None
    cand = f"{prefix}_{int(num) + 1:0{len(num)}d}{Path(fp).suffix}"
    if cand in front_names:
        return None
    p = raw_dir / cand
    return p if p.is_file() else None


def _features(back_path: Path) -> list[float] | None:
    """(border_lstd, scuff_median) via the estimator's own selection + probes."""
    try:
        img = Image.open(back_path).convert("RGB")
    except Exception:
        return None
    selected = ce._select_card(img, TH)
    if selected is None:
        return None
    lab, _blue, views, starts, inner_ends, _canonical, _flags = selected
    border_lstd = ce._border_lstd(lab, views, starts, inner_ends)
    scuffed = ce._border_scuff(lab, views, starts, inner_ends, TH)
    scuff_median = 0.0
    if scuffed is not None:
        _blend, fracs = scuffed
        sv = sorted(fracs.values())
        if len(sv) >= 2:
            scuff_median = 0.5 * (sv[len(sv) // 2 - 1] + sv[len(sv) // 2])
    return [border_lstd, scuff_median]


def _load_dataset(sessions: list[tuple[str, Path]], dump_labels: Path | None):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    X: list[list[float]] = []
    y: list[int] = []
    labels_dump: dict[str, dict] = {}
    try:
        for sid, raw_dir in sessions:
            row = conn.execute(
                "SELECT data FROM session_store WHERE id = ? AND user_id = 'dev-user'", (sid,)
            ).fetchone()
            if row is None:
                print(f"  !! session not found: {sid}")
                continue
            cards = json.loads(row["data"]).get("cards", [])
            front_names = {
                Path(c["preview"]).name for c in cards if c.get("preview") and not c["preview"].startswith("data:")
            }
            n = 0
            for c in cards:
                if c.get("status") != "identified":
                    continue
                cond = (c.get("listing") or {}).get("condition")
                if not cond:
                    continue
                back = _resolve_back(c, raw_dir, front_names)
                if back is None:
                    continue
                feats = _features(back)
                if feats is None:
                    continue
                X.append(feats)
                y.append(0 if cond == "NM" else 1)
                labels_dump[f"{sid}/{back.name}"] = {"condition": cond, "worn": int(cond != "NM")}
                n += 1
            print(f"  {sid}: {n} labeled backs")
    finally:
        conn.close()
    if dump_labels is not None:
        dump_labels.write_text(json.dumps(labels_dump, indent=2))
        print(f"  wrote labels -> {dump_labels} ({len(labels_dump)})")
    return np.array(X, dtype=np.float64), np.array(y, dtype=int)


def _fit(X, y, l2=1.5, iters=12000, lr=0.3):
    """Class-balanced logistic via full-batch gradient descent (numpy — the
    backend ships no sklearn; mirrors body_finish's trainer)."""
    mu = X.mean(0)
    sd = X.std(0) + 1e-6
    Xs = (X - mu) / sd
    Xb = np.hstack([np.ones((len(Xs), 1)), Xs])
    w = np.zeros(Xb.shape[1])
    pos_weight = (y == 0).sum() / max((y == 1).sum(), 1)
    sw = np.where(y == 1, pos_weight, 1.0)
    for _ in range(iters):
        p = 1.0 / (1.0 + np.exp(-(Xb @ w)))
        grad = Xb.T @ ((p - y) * sw) / len(y)
        grad[1:] += l2 * w[1:] / len(y)
        w -= lr * grad
    return w, mu, sd


def _auc(scores, y):
    pos, neg = scores[y == 1], scores[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return float("nan")
    return float((pos[:, None] > neg[None, :]).mean() + 0.5 * (pos[:, None] == neg[None, :]).mean())


def _cv_auc(X, y, k=5, seed=3):
    rng = np.random.RandomState(seed)
    idx = np.arange(len(y))
    folds = [[] for _ in range(k)]
    for cls in (0, 1):
        ci = idx[y == cls]
        rng.shuffle(ci)
        for i, c in enumerate(ci):
            folds[i % k].append(c)
    oof = np.zeros(len(y))
    for i in range(k):
        te = np.array(folds[i])
        tr = np.concatenate([np.array(folds[j]) for j in range(k) if j != i])
        w, mu, sd = _fit(X[tr], y[tr])
        Xs = (X[te] - mu) / sd
        oof[te] = 1.0 / (1.0 + np.exp(-(w[0] + Xs @ w[1:])))
    return _auc(oof, y)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--session",
        action="append",
        required=True,
        metavar="SESSION_ID:RAW_DIR",
        help="Repeatable. e.g. watcher-w1-box1-28:data/raw_cache/box1-28-raw",
    )
    ap.add_argument("--threshold", type=float, default=0.6, help="P(worn) at/above which to floor a clean read to LP")
    ap.add_argument("--dump-labels", type=Path, default=None)
    args = ap.parse_args()

    sessions = []
    for spec in args.session:
        sid, _, raw = spec.partition(":")
        sessions.append((sid, Path(raw)))

    print("loading dataset:")
    X, y = _load_dataset(sessions, args.dump_labels)
    if len(X) < 20 or y.sum() < 5:
        sys.exit(f"too few labeled backs ({len(X)} total, {int(y.sum())} worn) to train")
    print(f"\ntotal: {len(X)} backs, {int(y.sum())} worn, {int((y == 0).sum())} clean")
    print(f"5-fold CV AUC = {_cv_auc(X, y):.3f}")

    w, mu, sd = _fit(X, y)
    scores = 1.0 / (1.0 + np.exp(-(w[0] + ((X - mu) / sd) @ w[1:])))
    pred = scores >= args.threshold
    tp = int((pred & (y == 1)).sum())
    fp = int((pred & (y == 0)).sum())
    print(f"coeffs: bias={w[0]:.3f} border_lstd={w[1]:.3f} scuff_median={w[2]:.3f}")
    print(f"in-sample @t={args.threshold}: recall={tp / max(y.sum(), 1):.2f} precision={tp / max(tp + fp, 1):.2f}")

    np.savez(
        MODEL_PATH,
        w=w,
        mu=mu,
        sd=sd,
        features=np.array(["border_lstd", "scuff_median"]),
        threshold=np.array(args.threshold),
        version=np.array(1),
    )
    print(f"\nsaved {MODEL_PATH}")
    print("NOTE: data/ is gitignored — commit with `git add -f data/back_wear_model.npz` if desired.")


if __name__ == "__main__":
    main()
