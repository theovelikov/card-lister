"""Photo-quality gate for phone camera captures.

A phone shot the grader can't use — no card found, card cut off or tiny, out
of focus, a glare patch on the card — is rejected with a message that tells the
user how to reshoot (``PhotoRejected``) instead of producing a garbage grade.
Only camera captures are gated (``analyze_images(..., capture=...)``): uploads
and eBay photos can legitimately be tight crops or low-res scans.

Sharpness is a physical-scale ratio of second-derivative energy: the card is
resampled to ``SHARP_REF_PX_PER_MM`` and to half that, and the variance of the
x and y second derivatives (Laplacian split by direction) at the fine scale is
divided by the same at the coarse scale. A sharp card keeps detail at 0.06 mm,
so the ratio stays high; defocus or shake removes exactly that band. Being a
ratio it's nearly independent of how busy the artwork is (absolute Laplacian
variance spans 5x across sharp cards), and taking the worse direction catches
one-directional motion blur that an isotropic Laplacian averages away.

Glare is clipped highlight: pixels blown out in every channel, in blobs at
least ``GLARE_MIN_MM`` thick (holo sparkle and fine print clip too, but thinly).
Wear's per-edge ``glare_<edge>`` flags aren't used: they fire on bright yellow
or whitened borders in 7 of the 26 real test photos, none of which has glare.
"""

from __future__ import annotations

import cv2
import numpy as np

from app.models.grader import Side
from app.services.grader.grade import DEFAULT_THRESHOLDS
from app.services.grader.rectify import Rectified

# Fine analysis scale for the sharpness ratio (coarse = half). Cards rectified
# below it are too coarse to judge focus; the low-res note covers them.
SHARP_REF_PX_PER_MM = 16.0
# Measured on the 25 real handheld iPhone photos in tests/data (sharp: 0.27-0.46)
# vs the same photos blurred: Gaussian sigma 2 px at 36 px/mm (~0.06 mm) gives
# 0.13-0.18, 9-15 px motion blur 0.11-0.17, sigma 1 (barely visible) 0.20-0.31.
BLUR_MAX_SHARPNESS = 0.2
# Glare: all channels at or above GLARE_LEVEL in blobs >= GLARE_MIN_MM thick,
# covering more than GLARE_MAX_FRAC of the card (0.5% ~ a 5 x 5.5 mm patch).
# The 26 real photos have 0.00% (their clipped pixels are all thin sparkle).
GLARE_LEVEL = 250
GLARE_MIN_MM = 1.5
GLARE_MAX_FRAC = 0.005
# Below this the card is too small in the frame for wear (the grade's low-res line).
MIN_PX_PER_MM = DEFAULT_THRESHOLDS.low_res_px_per_mm

_NOT_FOUND_FLAGS = frozenset({"card_not_detected", "card_fills_frame"})

NOT_FOUND = (
    "card not found. Lay it flat on a plain, dark surface and fill most of the frame with it, all four corners in view."
)
CUT_OFF = "part of the card is outside the photo. Step back a little so all four corners show with table around them."
TOO_SMALL = "the card is too small in the photo. Move closer so it fills most of the frame."
BLURRY = "photo is blurry. Hold the phone steady, tap the card to focus, and shoot in good light."
GLARE = "too much glare on the card. Tilt the phone slightly or move away from the overhead light."


class PhotoRejected(ValueError):
    """A camera capture the grader can't use; ``str()`` is the user-facing message.

    The message starts with the side to reshoot ("Front photo: ..." /
    "Back photo: ..."); the phone UI keys its Retake button off that prefix."""

    def __init__(self, side: Side, reason: str) -> None:
        super().__init__(f"{side.capitalize()} photo: {reason}")
        self.side = side
        self.reason = reason


def sharpness(card_bgr: np.ndarray, px_per_mm: float) -> float | None:
    """Fine/coarse second-derivative energy ratio (see module docstring); None if the card is too coarse."""
    if px_per_mm < SHARP_REF_PX_PER_MM:
        return None
    gray = cv2.cvtColor(card_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    inset = round(0.03 * w)  # skip the cut edge: the background step there isn't card detail
    gray = gray[inset : h - inset, inset : w - inset]
    energy = []
    for ref in (SHARP_REF_PX_PER_MM, SHARP_REF_PX_PER_MM / 2):
        s = ref / px_per_mm
        g = cv2.resize(gray, None, fx=s, fy=s, interpolation=cv2.INTER_AREA).astype(np.float32)
        energy.append((cv2.Sobel(g, cv2.CV_32F, 2, 0).var(), cv2.Sobel(g, cv2.CV_32F, 0, 2).var()))
    (fx, fy), (cx, cy) = energy
    return float(min(fx / max(cx, 1e-6), fy / max(cy, 1e-6)))


def glare_fraction(card_bgr: np.ndarray, px_per_mm: float) -> float:
    """Share of the card covered by thick blown-out highlight blobs (see module docstring)."""
    clipped = (card_bgr.min(axis=2) >= GLARE_LEVEL).astype(np.uint8)
    if not clipped.any():
        return 0.0
    _n, labels = cv2.connectedComponents(clipped, connectivity=8)
    dist = cv2.distanceTransform(clipped, cv2.DIST_L2, 3)
    thick = np.unique(labels[dist >= 0.5 * GLARE_MIN_MM * px_per_mm])
    thick = thick[thick > 0]
    return float(np.isin(labels, thick).mean()) if thick.size else 0.0


def is_blurry(sharp: float | None) -> bool:
    return sharp is not None and sharp < BLUR_MAX_SHARPNESS


def check_capture(rect: Rectified, sharp: float | None) -> str | None:
    """Why this rectified capture can't be graded (the reshoot advice), or None if it's usable."""
    if _NOT_FOUND_FLAGS.intersection(rect.flags):
        return NOT_FOUND
    if "card_cut_off" in rect.flags:
        return CUT_OFF
    if rect.px_per_mm < MIN_PX_PER_MM:
        return TOO_SMALL
    if is_blurry(sharp):
        return BLURRY
    if glare_fraction(rect.image, rect.px_per_mm) > GLARE_MAX_FRAC:
        return GLARE
    return None
