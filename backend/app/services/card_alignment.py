"""Register a scan against its catalog image, in card space.

The review page's identity strip magnifies the same sliver of a scan and of the
matched catalog image side by side, addressing both in *card* space: a fraction
of the card face, arrived at through the scan's measured corners
(``card_quad_fractions``). That removes the framing error but not all of it —
measured over the stored corpus, the same point on the card still lands ~0.6% of
the card's size apart between the two, which at the strip's default 3x zoom is
~12 CSS px against text ~13 px tall.

The residual is per-card scatter, not a bias (its signed median is ~0 in every
region), so it cannot be tuned out of the corner detector: the quad is right to
within its own precision, and that precision is the error. What removes it is
measuring the two images against each other, once per card — an ECC affine fit
of the catalog image onto the warped scan, which takes the identity band to
~0.15% (~2.6 CSS px, under a text stroke) and improves the title and art bands
too, so panning stays registered.

The fit is returned in normalised card space, so callers never learn the working
resolution, and it is returned only when several guards hold — a rejected fit
gives back None, which is exactly the uncorrected behaviour callers had before.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

from app.services.preprocessing import (
    ASPECT_TOLERANCE,
    POKEMON_CARD_ASPECT,
    card_quad_fractions,
    four_point_transform,
    pil_to_cv2,
)

logger = logging.getLogger(__name__)

# The common card box both images are warped into: 2.5x3.5in at 400 dpi, so the
# pixel grid is square and a scale or rotation reads the same on both axes.
BOX_W, BOX_H = 1000, 1400

# ECC runs on a /8 copy (125x175). Registration is a low-frequency problem and
# the residual being chased is ~1% of the card, so the detail thrown away here
# is noise; it is also what keeps the fit at ~5ms.
_ECC_DOWNSCALE = 8
_ECC_CRITERIA = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 120, 1e-5)
_ECC_GAUSS_FILT = 5

# Acceptance guards, from the measured distribution over 120 corpus pairs:
# correct pairs sit well inside all four, and they reject 110 of 120 pairs that
# were deliberately mismatched.
_MIN_CONFIDENCE = 0.5  # correct p05 0.70; mismatched median 0.43
_SCALE_BOUNDS = (0.92, 1.08)  # correct p90 1.078 — +-5% costs good fits for nothing
_MAX_ROTATION_DEG = 3.0  # correct median 0.32 deg; the quad is already levelled
_MAX_TRANSLATION = 0.05  # correct p95 0.037, as a fraction of the card


@dataclass(frozen=True)
class CardAlignment:
    """An affine from catalog card space to scan card space, both normalised 0..1.

    ``(a, b, tx; c, d, ty)`` reads as ``scan = A @ catalog + t``: a point given
    as a fraction of the catalog card face comes back as the fraction of the
    scan's card face showing the same printing.
    """

    a: float
    b: float
    tx: float
    c: float
    d: float
    ty: float
    confidence: float

    def as_rows(self) -> list[list[float]]:
        return [[self.a, self.b, self.tx], [self.c, self.d, self.ty]]


def to_card_box(image: Image.Image, quad: list[list[float]] | None) -> np.ndarray:
    """Warp an image into the common card box, straightening it by ``quad``.

    ``quad`` None means the image is already nothing but the card — every
    catalog image, and a scan whose corners could not be found. That is the same
    fallback the strip itself makes, so the two stay in the same card space.
    """
    cv_img = pil_to_cv2(image)
    if quad is not None:
        h, w = cv_img.shape[:2]
        pts = np.array([[x * w, y * h] for x, y in quad], dtype=np.float32)
        cv_img = four_point_transform(cv_img, pts)
    if cv_img.shape[1] > cv_img.shape[0]:
        # Landscape means the card is on its side, as extract_card_from_scan
        # also has to handle.
        cv_img = cv2.rotate(cv_img, cv2.ROTATE_90_CLOCKWISE)
    return cv2.resize(cv_img, (BOX_W, BOX_H), interpolation=cv2.INTER_AREA)


def _ecc_input(box: np.ndarray) -> np.ndarray:
    """Grey, downscale and z-normalise a card box for ECC."""
    grey = cv2.cvtColor(box, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(
        grey,
        (BOX_W // _ECC_DOWNSCALE, BOX_H // _ECC_DOWNSCALE),
        interpolation=cv2.INTER_AREA,
    ).astype(np.float32)
    std = float(small.std())
    return (small - float(small.mean())) / (std if std > 1e-6 else 1.0)


def _is_card_shaped(image: Image.Image) -> bool:
    w, h = image.size
    if min(w, h) < 50:
        return False
    return abs(min(w, h) / max(w, h) - POKEMON_CARD_ASPECT) <= ASPECT_TOLERANCE


def _decompose(matrix: np.ndarray) -> tuple[float, float, float]:
    """Return ``(min singular value, max singular value, rotation in degrees)``.

    The box has square pixels, so the SVD of the linear part separates cleanly
    into "how much bigger" and "how much turned" without an aspect correction.
    """
    u, s, vt = np.linalg.svd(matrix[:, :2])
    rot = u @ vt
    return float(s.min()), float(s.max()), math.degrees(math.atan2(float(rot[1, 0]), float(rot[0, 0])))


def _accept(warp: np.ndarray, translation: np.ndarray, confidence: float) -> bool:
    """Whether a fit is safe to apply, against the guard constants above.

    ``warp`` is the pixel-space matrix; ``translation`` is its offset already in
    fractions of the card, which is the scale the bound is stated in.
    """
    if not np.isfinite(warp).all() or confidence < _MIN_CONFIDENCE:
        return False
    scale_lo, scale_hi, rotation = _decompose(warp)
    if scale_lo < _SCALE_BOUNDS[0] or scale_hi > _SCALE_BOUNDS[1]:
        return False
    if abs(rotation) > _MAX_ROTATION_DEG:
        return False
    return max(abs(float(translation[0])), abs(float(translation[1]))) <= _MAX_TRANSLATION


def align_scan_to_catalog(
    scan: Image.Image,
    catalog: Image.Image,
    *,
    scan_quad: list[list[float]] | None = None,
) -> CardAlignment | None:
    """Fit the catalog image onto the scan, in card space. None when unsafe.

    ``scan_quad`` is the scan's corners as fractions if they are already known
    (the caller usually has them cached); it is detected here otherwise.

    Returning None on any doubt is deliberate: an unapplied correction leaves the
    caller exactly where it was, while a bad one would aim a magnified crop
    somewhere else on the card.
    """
    if not _is_card_shaped(catalog):
        return None

    quad = scan_quad if scan_quad is not None else card_quad_fractions(scan)
    scan_box = to_card_box(scan, quad)
    catalog_box = to_card_box(catalog, None)

    warp = np.eye(2, 3, dtype=np.float32)
    try:
        confidence, warp = cv2.findTransformECC(
            _ecc_input(catalog_box),
            _ecc_input(scan_box),
            warp,
            cv2.MOTION_AFFINE,
            _ECC_CRITERIA,
            None,
            _ECC_GAUSS_FILT,
        )
    except cv2.error:
        # ECC raises rather than converging on a pair with no shared structure —
        # which is most of the value of this guard.
        return None

    # Into normalised card space: A_norm = N @ A @ N^-1, t_norm = N @ t.
    n = np.diag([1.0 / (BOX_W // _ECC_DOWNSCALE), 1.0 / (BOX_H // _ECC_DOWNSCALE)])
    linear = n @ warp[:, :2] @ np.linalg.inv(n)
    translation = n @ warp[:, 2]

    if not _accept(warp, translation, confidence):
        return None

    return CardAlignment(
        a=float(linear[0, 0]),
        b=float(linear[0, 1]),
        tx=float(translation[0]),
        c=float(linear[1, 0]),
        d=float(linear[1, 1]),
        ty=float(translation[1]),
        confidence=float(confidence),
    )
