"""Learned body-finish classifier: foiled body vs matte body (front scan).

Hand-engineered chroma/periodicity stats measurably fail on modern silver
mosaic, mandala, and smooth prismatic reverses; this replaces them as the
PRIMARY body signal. Recipe mirrors the watermark-shape model: fixed body-band
patches → physical sheen features (multi-scale luminance grain + smooth
low-frequency sheen gradients + chroma spread) → logistic regression,
numpy-only at inference. Trained by ``scripts/train_body_finish.py`` from
``data/finish_labels_{box5_27,box1_28,tcg4_15}.json`` (vision-labeled or
user-audited raw scans; tcg4_15 supplies the matte-common negatives);
model at ``data/body_finish_model.npz``. Without the model file every entry
point returns ``None`` and the caller falls back to the legacy chroma path.
"""

from __future__ import annotations

import logging
import threading

import cv2
import numpy as np
from PIL import Image

from app.config import DATA_DIR

logger = logging.getLogger(__name__)

MODEL_PATH = DATA_DIR / "body_finish_model.npz"

PATCH = 96
BAND = (0.06, 0.58, 0.94, 0.88)
GRID = (6, 2)
TARGET_H = 300

_lock = threading.Lock()
_model: dict | None | bool = False  # False = not loaded yet


def patch_features(patch_bgr: np.ndarray) -> np.ndarray:
    """Physical foil-sheen signature (19 dims), not motif shape."""
    lab = cv2.cvtColor(patch_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    hsv = cv2.cvtColor(patch_bgr, cv2.COLOR_BGR2HSV).astype(np.float32)
    L, a, b = lab[:, :, 0], lab[:, :, 1], lab[:, :, 2]
    hp1 = L - cv2.GaussianBlur(L, (0, 0), 1.0)
    hp2 = L - cv2.GaussianBlur(L, (0, 0), 2.5)
    hp4 = L - cv2.GaussianBlur(L, (0, 0), 6.0)
    lap = cv2.Laplacian(L, cv2.CV_32F)
    e1, e2, e4 = float(hp1.std()), float(hp2.std()), float(hp4.std())
    # Smooth prismatic/mirror sheen: broad low-frequency luminance + chroma
    # gradients across the patch (rainbow banding), invisible to grain stats.
    Ls = cv2.GaussianBlur(L, (0, 0), 8)
    as_ = cv2.GaussianBlur(a, (0, 0), 8)
    bs = cv2.GaussianBlur(b, (0, 0), 8)

    def gmag(im: np.ndarray) -> float:
        gx = cv2.Sobel(im, cv2.CV_32F, 1, 0, ksize=5)
        gy = cv2.Sobel(im, cv2.CV_32F, 0, 1, ksize=5)
        return float(np.sqrt(gx * gx + gy * gy).mean())

    return np.array(
        [
            e1,
            e2,
            e4,
            e1 / (e4 + 1e-3),
            float(lap.std()),
            float(L.std()),
            float(L.mean()),
            float(a.std()),
            float(b.std()),
            float(np.sqrt(a.std() ** 2 + b.std() ** 2) / (L.std() + 1e-3)),
            float(hsv[:, :, 1].std() / 255.0),
            float(hsv[:, :, 1].mean() / 255.0),
            float((L > 235).mean()),
            float((np.abs(hp2) > 8).mean()),
            gmag(Ls),
            gmag(as_),
            gmag(bs),
            float(as_.max() - as_.min()),
            float(bs.max() - bs.min()),
            # watermark-ghost / prism banding: slow luminance swing across the
            # patch that survives heavy smoothing (matte flat print has none)
            float(Ls.max() - Ls.min()),
            float(Ls.std()),
            *_bright_chroma(L, a, b),
        ],
        dtype=np.float32,
    )


def _bright_chroma(L: np.ndarray, a: np.ndarray, b: np.ndarray) -> list[float]:
    """Rainbow tint in bright print: matte white scans neutral, prism foil
    carries shifting color casts. Median-cast-removed chroma of L>200 pixels."""
    m = L > 200
    if m.sum() < 200:
        return [0.0, 0.0]
    av = a[m] - np.median(a[m])
    bv = b[m] - np.median(b[m])
    chroma = np.sqrt(av * av + bv * bv)
    return [float(np.percentile(chroma, 90)), float(av.std() + bv.std())]


def card_patches(front_image: Image.Image) -> list[np.ndarray]:
    """Fixed grid of body-band patches from the raw front scan."""
    a = cv2.cvtColor(np.asarray(front_image.convert("RGB")), cv2.COLOR_RGB2BGR)
    h, w = a.shape[:2]
    left, top, right, bottom = BAND
    band = a[int(top * h) : int(bottom * h), int(left * w) : int(right * w)]
    bh, bw = band.shape[:2]
    if bh < 8 or bw < 8:
        return []
    if bh != TARGET_H:
        band = cv2.resize(band, (max(PATCH, round(bw * TARGET_H / bh)), TARGET_H), interpolation=cv2.INTER_AREA)
        bh, bw = band.shape[:2]
    out = []
    nx, ny = GRID
    for iy in range(ny):
        for ix in range(nx):
            cx = int((ix + 0.5) * bw / nx)
            cy = int((iy + 0.5) * bh / ny)
            x0 = int(np.clip(cx - PATCH // 2, 0, bw - PATCH))
            y0 = int(np.clip(cy - PATCH // 2, 0, bh - PATCH))
            out.append(band[y0 : y0 + PATCH, x0 : x0 + PATCH])
    return out


def feature_map(Xn: np.ndarray) -> np.ndarray:
    """Quadratic expansion of standardized features (shared by train + inference)."""
    return np.concatenate([Xn, Xn * Xn], axis=-1)


def _load() -> dict | None:
    global _model
    with _lock:
        if _model is False:
            try:
                d = np.load(MODEL_PATH)
                _model = {
                    "w": d["weights"].astype(np.float64),
                    "b": float(d["bias"][0]),
                    "mu": d["mu"].astype(np.float64),
                    "sd": d["sd"].astype(np.float64),
                    "knn_X": d["knn_X"].astype(np.float64) if "knn_X" in d else None,
                    "knn_y": d["knn_y"].astype(np.float64) if "knn_y" in d else None,
                }
            except (OSError, KeyError, ValueError):
                _model = None
        return _model or None


def reset_model_cache() -> None:
    global _model
    with _lock:
        _model = False


def body_foil_prob(front_image: Image.Image) -> float | None:
    """Probability the card BODY is foiled (reverse family). None = no model
    or unusable input. Never raises."""
    try:
        m = _load()
        if m is None:
            return None
        patches = card_patches(front_image)
        if not patches:
            return None
        X = np.stack([patch_features(p) for p in patches]).astype(np.float64)
        Xn = feature_map((X - m["mu"]) / m["sd"])
        p = 1.0 / (1.0 + np.exp(-(Xn @ m["w"] + m["b"])))
        if m["knn_X"] is not None:
            # blend with patch-level kNN over the training set: catches foil
            # families the parametric fit can't separate (prism/cracked-ice)
            d = ((Xn[:, None, :] - m["knn_X"][None, :, :]) ** 2).sum(-1)
            nn = np.argsort(d, axis=1)[:, :15]
            p = 0.5 * p + 0.5 * m["knn_y"][nn].mean(axis=1)
        return float(0.5 * p.mean() + 0.5 * np.quantile(p, 0.75))
    except Exception:
        logger.warning("body-finish inference failed", exc_info=True)
        return None
