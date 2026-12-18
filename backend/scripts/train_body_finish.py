#!/usr/bin/env python3
"""Train the learned body-finish classifier (foiled body vs matte body).

Hand-engineered chroma/periodicity features measurably fail on modern silver
mosaic and mandala reverses (see condition/finish memory 2026-07-15); this is
the learned replacement, following the watermark-shape model recipe: fixed
crops -> HOG + texture stats -> nearest centroid, numpy-only at inference.

Dataset: ``data/finish_labels_box5_27.json`` + ``finish_labels_box1_28.json``
(vision-labeled, user-audited raw scans) + ``finish_labels_tcg4_15.json``
(253 user-asserted all-matte commons — the tcg4-14/15 batches false-fired en
masse when the model had only 2 true-normal bodies to learn matte from).
Body-band patches are sampled per card; the split is PER CARD so patches from
one card never straddle train/holdout.

Classes:
  foiled — reverse_holo bodies (mosaic/mandala/chevron/rainbow foil)
  matte  — holo + normal bodies (foil, if any, lives in the artwork window)

Full-art cards are excluded (their body IS foil but their label is holo).

Writes ``data/body_finish_model.npz`` (centroids, feature scaler, meta).
Usage: .venv/bin/python scripts/train_body_finish.py [--labels PATH] [--seed N]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import app.db.inventory_db  # noqa: F401
from app.config import DATA_DIR

MODEL_PATH = DATA_DIR / "body_finish_model.npz"
FULL_ART = {54, 55, 56, 57, 113}

from app.services.body_finish import (
    BAND,
    GRID,
    PATCH,
    TARGET_H,
    card_patches,
    feature_map,
    patch_features,
    reset_model_cache,
)
from app.services.body_finish import MODEL_PATH as _SVC_MODEL_PATH

assert _SVC_MODEL_PATH == MODEL_PATH


def _card_patches_path(path: str):
    from PIL import Image as _Image

    return card_patches(_Image.open(path).convert("RGB"))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--labels",
        type=Path,
        nargs="+",
        default=[
            DATA_DIR / "finish_labels_box5_27.json",
            DATA_DIR / "finish_labels_box1_28.json",
            DATA_DIR / "finish_labels_tcg4_15.json",
            DATA_DIR / "finish_labels_tcg_confirmed.json",
        ],
        help="Label files to merge; idx must be unique ACROSS files (Box1-28 uses 1000+position, tcg4-15 uses 2000+position, tcg_confirmed 3000+)",
    )
    ap.add_argument("--seed", type=int, default=13)
    args = ap.parse_args()

    rows = []
    for labels_path in args.labels:
        with open(labels_path) as fh:
            rows.extend(json.load(fh))
    if len({r["idx"] for r in rows}) != len(rows):
        sys.exit("duplicate idx across label files")
    rows = [r for r in rows if r["idx"] not in FULL_ART and r["label"] in ("reverse_holo", "holo", "normal")]
    rng = np.random.default_rng(args.seed)
    rng.shuffle(rows)

    from PIL import Image as _I

    from app.services.body_finish import card_patches as _cp

    X, y, card_of = [], [], []
    for r in rows:
        cls = 1 if r["label"] == "reverse_holo" else 0
        img = _I.open(r["front"]).convert("RGB")
        w0, h0 = img.size
        # augmentation: original + slight crop-shift/scale variants
        variants = [
            img,
            img.crop((int(0.015 * w0), int(0.01 * h0), w0, h0)),
            img.crop((0, 0, int(0.985 * w0), int(0.99 * h0))),
        ]
        for v in variants:
            for p in _cp(v):
                X.append(patch_features(p))
                y.append(cls)
                card_of.append(r["idx"])
    X = np.stack(X)
    y = np.array(y)
    card_of = np.array(card_of)
    print(f"dataset: {X.shape[0]} patches from {len(rows)} cards, dim={X.shape[1]}")

    def fit(Xt: np.ndarray, yt: np.ndarray) -> tuple[np.ndarray, float]:
        # L2-regularized logistic regression, class-balanced, plain GD.
        w = np.zeros(Xt.shape[1], dtype=np.float64)
        b0 = 0.0
        pos_w = (yt == 0).sum() / max((yt == 1).sum(), 1)
        sample_w = np.where(yt == 1, pos_w, 1.0)
        lr, lam = 0.1, 1e-3
        for _ in range(3000):
            p = 1.0 / (1.0 + np.exp(-(Xt @ w + b0)))
            w -= lr * (((p - yt) * sample_w) @ Xt / len(yt) + lam * w)
            b0 -= lr * float(((p - yt) * sample_w).mean())
        return w, b0

    def card_score(p: np.ndarray) -> float:
        # blend mean with 75th-percentile patch: locally-subtle foil (watermark
        # stamps, sheen bands) counts without one outlier patch deciding alone.
        return float(0.5 * p.mean() + 0.5 * np.quantile(p, 0.75))

    truth = {r["idx"]: 1 if r["label"] == "reverse_holo" else 0 for r in rows}
    cards = [r["idx"] for r in rows]

    # ---- 5-fold cross-validation over CARDS ----
    folds = np.array_split(np.array(cards), 5)
    all_wrong = []
    accs = []
    for fold in folds:
        hold = np.isin(card_of, fold)
        mu = X[~hold].mean(axis=0)
        sd = X[~hold].std(axis=0) + 1e-6
        Xn = feature_map((X - mu) / sd)
        w, b0 = fit(Xn[~hold], y[~hold].astype(np.float32))
        wrong = []
        for cidx in fold:
            m = card_of == cidx
            p_log = 1.0 / (1.0 + np.exp(-(Xn[m] @ w + b0)))
            # kNN over training patches (same-card patches are already excluded
            # because the whole card is in the fold)
            d = ((Xn[m][:, None, :] - Xn[~hold][None, :, :]) ** 2).sum(-1)
            nn = np.argsort(d, axis=1)[:, :15]
            p_knn = y[~hold][nn].mean(axis=1)
            p = 0.5 * p_log + 0.5 * p_knn
            s = card_score(p)
            if (1 if s >= 0.5 else 0) != truth[cidx]:
                wrong.append((int(cidx), round(s, 2), truth[cidx]))
        accs.append(1 - len(wrong) / len(fold))
        all_wrong += wrong
    print(f"5-fold CV per-card acc: {np.mean(accs):.3f} (folds: {[round(a, 3) for a in accs]})")
    print(f"CV misclassified: {all_wrong}")

    # ---- final model on ALL cards ----
    mu = X.mean(axis=0)
    sd = X.std(axis=0) + 1e-6
    Xn = feature_map((X - mu) / sd)
    w, b0 = fit(Xn, y.astype(np.float32))
    np.savez_compressed(
        MODEL_PATH,
        weights=w,
        bias=np.array([b0]),
        knn_X=Xn.astype(np.float32),
        knn_y=y.astype(np.uint8),
        mu=mu,
        sd=sd,
        patch=PATCH,
        band=np.array(BAND, dtype=np.float32),
        grid=np.array(GRID),
        target_h=TARGET_H,
    )
    reset_model_cache()
    print(f"model (trained on all {len(rows)} cards) -> {MODEL_PATH}")


if __name__ == "__main__":
    main()
