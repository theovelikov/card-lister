"""CV-based card-finish *pattern* detector (FRONT-of-card analysis).

The finish estimator (:mod:`app.services.finish_estimation`) decides only *where*
the holofoil sits — Normal / Reverse Holo / Holo — and emits ``pattern_undecided``
the moment an exotic reverse (a ball watermark, a cosmos speckle, a cracked-ice
facet, …) is among the priced candidates.  This module is the *pattern* stage:
it reports what motif is physically printed on the foil so a later decision stage
can turn ``pattern_undecided`` into a named finish.

It is deliberately a REPORTER, not a decider.  ``analyze_pattern`` returns a
:class:`PatternResult` describing the foil topology, the detected motif family,
and every raw metric it measured — but it never looks at the card's candidate
finishes and never names a user-facing finish.  The DECISION (which candidate the
pattern implies, whether to abstain) happens in a separate stage that owns the
candidate set and the deterministic per-species priors.

Two stages:

  * **Stage 1 — foil-region topology.**  Reusing the finish estimator's
    chroma-noise foil score, three regions are probed — the artwork window
    (``STANDARD_CROP``), the body/text panel below it, and the outer border ring
    (the frame outside both).  Foil presence per region gives a topology:
    ``artwork_only`` (classic Holo), ``body_only`` / ``whole_card``
    (reverse-family, ex-etch), or ``none`` (Normal).  The foil score is
    chroma-noise based ON PURPOSE: XY/SWSH normals carry a printed low-frequency
    *luminance* mottle in the body that a brightness-based foil test would read
    as foil, so no luminance evidence is ever added here.

  * **Stage 2 — motif detectors.**  On the body panel (and the border ring where
    noted) four detectors run:

      1. *Giant watermark* (ASC family): one huge low-contrast lightness lift —
         a ball / Team-Rocket "R" / energy-glyph — filling ≥35% of the panel.
      2. *Tiled motif* (Black Bolt / White Flare balls, SV mosaic): a periodic
         off-centre autocorrelation peak; circular tiles ⇒ ``tiled``, angular
         glyph tiles / a big SV pinwheel ⇒ ``sv_mosaic``.
      3. *Speckle / facet* (Cosmos vs Cracked Ice): dense tiny bright dots over
         dark ink ⇒ ``speckle``; long straight diagonal facet edges ⇒ ``facet``.
      4. *Whole-card etch* (Prismatic-Evolutions balls, ex holo): whole-card
         topology + a dominant gradient orientation, with no tiling/watermark.

Priority when several fire: ``giant_watermark`` > ``tiled`` / ``sv_mosaic`` >
``facet`` > ``speckle`` > ``whole_card_etch`` > ``none``.  Every raw metric is
recorded regardless of the winner so a later calibration pass can re-cut the
thresholds.

This is **suggest-only** and shares the finish estimator's contract: it never
raises (blanket except → ``logger.warning`` → ``None``) and returns ``None`` when
there is no usable card front to measure (blank/garbage/too small).  Every numeric
knob lives on :class:`PatternThresholds`; the defaults are a starting point tuned
against a small labelled scan pool, NOT ground truth.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import cv2
import numpy as np
from PIL import Image

from app.services.finish_estimation import (
    DEFAULT_THRESHOLDS as _FINISH_THRESHOLDS,
)
from app.services.finish_estimation import (
    _foil_score,
    _isolate_card,
    _region,
    _region_stats,
)
from app.services.preprocessing import STANDARD_CROP

logger = logging.getLogger(__name__)

# Motif families this module can report.
FAMILIES: frozenset[str] = frozenset(
    {"none", "giant_watermark", "tiled", "speckle", "facet", "sv_mosaic", "whole_card_etch"}
)
# Foil-topology labels.
TOPOLOGIES: frozenset[str] = frozenset({"artwork_only", "body_only", "whole_card", "none"})


@dataclass(frozen=True)
class PatternThresholds:
    """All tunable knobs for :func:`analyze_pattern`.

    Expected to be recalibrated against a labelled scan pool; the defaults are a
    reasonable starting point tuned on a handful of known-label fronts only.
    """

    # ---- region geometry (fractions of the isolated-card crop) --------------
    # Artwork = STANDARD_CROP illustration window; body = the text/attack panel
    # below it (where reverse foil and ASC watermarks land); border = a thin ring
    # of the outer frame, probed as four strips outside both other regions.
    artwork_region: tuple[float, float, float, float] = STANDARD_CROP
    body_region: tuple[float, float, float, float] = (0.10, 0.60, 0.90, 0.90)
    border_inner_frac: float = 0.012  # skip the extreme edge (crop warp / bed sliver)
    border_outer_frac: float = 0.070  # ring depth inward from the card edge

    # ---- Stage 1: foil-topology gates (on the reused chroma foil score) ------
    # A region counts as foiled when its finish-estimator foil score clears the
    # gate. Body/border are the reliable signals; artwork foil is weak (busy art
    # reads high) so its gate mainly separates "some illustration foil" from a
    # dead-flat matte card.
    body_foil_high: float = 0.30
    border_foil_high: float = 0.26
    art_foil_high: float = 0.32

    # ---- quality gate --------------------------------------------------------
    # Below this artwork mean-saturation there is no card illustration to measure
    # (blank / bed / garbage) → abstain (return None).
    min_artwork_saturation: float = 0.03

    # ---- Learned watermark-shape classifier ----------------------------------
    # cv2-HOG nearest-centroid over the canonical lift crop; trained by
    # scripts/train_watermark_shape.py into data/watermark_shape_model.npz.
    shape_crop_size: int = 96  # square crop side fed to HOG
    shape_margin_min: float = 0.02  # top1-top2 cosine gap below this ⇒ abstain

    # ---- Giant-watermark detector -------------------------------------------
    # Two complementary cues. (1) A ball watermark is a big circle: one strong
    # Hough circle in the body whose radius is a large fraction of card width.
    # On real (foil-grainy) scans this is the robust cue — the ball's printed
    # OUTLINE survives even when the interior reads as a broken ring. (2) The
    # LIFT-BLOB cue for angular / organic watermarks (Team-Rocket "R", energy
    # glyph) that are not circles: band-pass the LAB-L channel (smear text with a
    # small blur, subtract a panel-scale blur to flatten the type tint), Otsu-
    # threshold the positive ~10-20% lightness lift, close, take the largest
    # component — but only when it is big AND centred in the panel (a bright
    # glare/bleed blob hugging the panel's top edge is not a watermark).
    wm_ball_search_min_r_frac: float = 0.13  # Hough big-circle search window (× card width)
    wm_ball_search_max_r_frac: float = 0.30
    wm_ball_min_r_frac: float = 0.20  # a giant ball's radius ≥ 20% of card width
    wm_ball_param2: float = 55.0  # Hough accumulator threshold (higher = stricter)
    wm_work_width: int = 220  # body panel is downsampled to this width for the lift blob
    wm_text_sigma_frac: float = 0.016  # small blur (× work width) to smear text strokes
    wm_bg_sigma_frac: float = 0.45  # large blur (× work width) ≈ panel-scale tint
    wm_close_frac: float = 0.035  # morphology-close kernel (× work width)
    wm_width_min: float = 0.35  # component bbox width ≥ 35% of panel width
    wm_width_max: float = 0.85  # ...but < 85%: a full-width blob is the panel itself
    #                             being Otsu-split (classic-holo / flat-etch bleed), not a motif
    wm_area_min: float = 0.12  # component area ≥ 12% of panel area
    wm_extent_min: float = 0.34  # area / bbox-area — rejects sparse rings (SV pinwheel)
    wm_center_lo: float = 0.20  # component centroid must sit within [lo, hi] of panel height
    wm_center_hi: float = 0.85  # (rejects top-edge glare blobs on classic holos)
    # Shape classification on the component:
    wm_circ_ball: float = 0.68  # circularity ≥ this + compact ⇒ ball
    wm_ball_aspect_max: float = 1.5  # ball bbox is roughly square
    wm_r_aspect_min: float = 1.4  # elongated angular ⇒ letter_r
    wm_glyph_circ_min: float = 0.40  # round-organic-but-not-ball ⇒ energy_glyph
    wm_undecided_band: float = 0.05  # circularity within this of the ball cutoff ⇒ undecided
    # Ball-vs-round-glyph disambiguation is deliberately NOT attempted with
    # geometric heuristics: on ~600px enhanced previews, equatorial-band edge
    # ratios, straight-line Hough spans, and half-disc two-tone asymmetry were
    # each tried against real ASC scans and all three overlap completely
    # between ball watermarks and round energy glyphs (psychic eye, grass
    # leaf, dragon emblem). Round watermarks therefore report shape=None with
    # the ``watermark_shape_undecided`` flag; a small learned shape classifier
    # (cv2 HOG + numpy nearest-centroid, trained on the labeled dataset by the
    # calibration script) is the planned decider.

    # ---- Tiled-motif / SV-mosaic detector -----------------------------------
    # A periodic tiling shows a strong off-centre 2-D autocorrelation peak. The
    # peak floor is deliberately high: enhanced-preview foil grain produces weak
    # spurious low-lag correlation (~0.2-0.3), so only a clean strong periodicity
    # (raw scans / synthetic tilings) trips it — preview-res tiled cards fall
    # through rather than mislabel a cosmos/holo as tiled.
    tile_work_width: int = 340  # panel downsample width for autocorrelation
    tile_norm_sigma_frac: float = 0.03  # local-contrast normalize sigma (× work width)
    tile_lag_min_frac: float = 0.07  # autocorr annulus, as fraction of card width
    tile_lag_max_frac: float = 0.28
    tile_peak_min: float = 0.40  # normalized off-centre autocorr peak ⇒ periodic tiling
    tile_small_min_r_frac: float = 0.020  # ball-tile Hough circle radius window (× card width)
    tile_small_max_r_frac: float = 0.090
    tile_small_count_min: int = 6  # ≥ this many ball tiles ⇒ tiled (circular)
    tile_big_r_frac: float = 0.11  # big-circle (SV pinwheel) Hough min radius (× card width)

    # ---- Speckle / facet detector -------------------------------------------
    speckle_bg_sigma_frac: float = 0.004  # high-pass sigma (× card width) to isolate dots
    speckle_k: float = 2.6  # spot threshold = mean + k·std of the high-pass
    speckle_max_diam_frac: float = 0.014  # a speckle dot is < ~1.4% of card width across
    speckle_density_min: float = 5.3  # small dots per 1000 region px ⇒ speckle (cosmos)
    # Cosmos's reliable signature is bright dots over DARK border ink; flat
    # mirror-foil grain also produces small bright spots but on a BRIGHT foil
    # border. Border speckle therefore only counts when the border is dark, and
    # body-only speckle needs a stricter floor (full-bleed cosmos energies).
    speckle_border_l_max: float = 120.0  # border median LAB-L must be below this
    speckle_body_density_min: float = 10.0  # body-only speckle floor (no dark border)
    facet_work_width: int = 460  # inner region downsampled before edge detection (kills grain)
    facet_inset_frac: float = 0.09  # skip the outer frame before edge detection
    facet_canny_lo: float = 60.0
    facet_canny_hi: float = 160.0
    facet_min_len_frac: float = 0.15  # a facet edge is a straight run ≥ 15% of the work width
    facet_diag_min_deg: float = 18.0  # only count non-axis-aligned lines (frames are axis-aligned)
    facet_min_count: int = 20  # ≥ this many long diagonal segments ⇒ facet

    # ---- Whole-card etch -----------------------------------------------------
    etch_dir_concentration_min: float = 0.14  # fraction of gradient energy in one orientation bin


DEFAULT_THRESHOLDS = PatternThresholds()


@dataclass(frozen=True)
class PatternResult:
    """What is physically printed on a card's foil (suggest-only, no decision)."""

    family: str  # one of FAMILIES
    watermark_shape: str | None  # "ball" | "letter_r" | "energy_glyph" | None (undecided/n-a)
    topology: str  # one of TOPOLOGIES
    metrics: dict[str, float] = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# small shared helpers
# ---------------------------------------------------------------------------


def _to_gray(bgr: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)


def _border_foil(card_bgr: np.ndarray, thresholds: PatternThresholds) -> float:
    """Median foil score across the four outer-frame strips.

    The frame is foiled on reverse-family / ex-etch cards and matte on a classic
    Holo or a Normal. Chroma-noise based, so the metallic silver frame (near-
    neutral, low chroma) does not fake foil.
    """
    h, w = card_bgr.shape[:2]
    inner, outer = thresholds.border_inner_frac, thresholds.border_outer_frac
    yi, yo = int(inner * h), int(outer * h)
    xi, xo = int(inner * w), int(outer * w)
    strips = [
        card_bgr[yi:yo, :],  # top
        card_bgr[h - yo : h - yi, :],  # bottom
        card_bgr[:, xi:xo],  # left
        card_bgr[:, w - xo : w - xi],  # right
    ]
    scores = []
    for strip in strips:
        if strip.shape[0] < _FINISH_THRESHOLDS.tile_size or strip.shape[1] < _FINISH_THRESHOLDS.tile_size:
            continue
        scores.append(_foil_score(_region_stats(strip, _FINISH_THRESHOLDS), _FINISH_THRESHOLDS))
    if not scores:
        return 0.0
    return float(np.median(scores))


def _largest_component(mask: np.ndarray) -> tuple[np.ndarray, int, tuple[int, int, int, int]] | None:
    """Largest foreground connected component: (component_mask, area, (x, y, w, h))."""
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    if n <= 1:
        return None
    idx = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    area = int(stats[idx, cv2.CC_STAT_AREA])
    x = int(stats[idx, cv2.CC_STAT_LEFT])
    y = int(stats[idx, cv2.CC_STAT_TOP])
    w = int(stats[idx, cv2.CC_STAT_WIDTH])
    h = int(stats[idx, cv2.CC_STAT_HEIGHT])
    return (labels == idx).astype(np.uint8), area, (x, y, w, h)


# ---------------------------------------------------------------------------
# Stage 2 detector 1 — giant watermark
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _WatermarkHit:
    present: bool  # a centred, big lift-blob (angular / organic watermark) is present
    shape: str | None
    undecided: bool
    width_frac: float
    area_frac: float
    extent: float
    circularity: float
    aspect: float
    rect_fill: float


def _body_big_circle(
    body_bgr: np.ndarray, card_w: int, thresholds: PatternThresholds
) -> tuple[float, float, float, float]:
    """``(radius_frac, cx, cy, r_px)`` of the strongest large Hough circle in the
    body panel, or all-zeros when none. A giant BALL watermark's printed outline
    is the one big circle that survives foil grain at preview resolution — but
    round energy glyphs (psychic eye, grass leaf) vote circles too, so the
    caller must confirm ball identity with :func:`_ball_band_score`."""
    gray = cv2.cvtColor(body_bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.medianBlur(gray, 5)
    min_r = max(4, int(thresholds.wm_ball_search_min_r_frac * card_w))
    max_r = max(min_r + 2, int(thresholds.wm_ball_search_max_r_frac * card_w))
    circles = cv2.HoughCircles(
        gray,
        cv2.HOUGH_GRADIENT,
        dp=1.2,
        minDist=float(card_w),
        param1=120,
        param2=thresholds.wm_ball_param2,
        minRadius=min_r,
        maxRadius=max_r,
    )
    if circles is None:
        return 0.0, 0.0, 0.0, 0.0
    best = circles[0, int(np.argmax(circles[0, :, 2]))]
    cx, cy, r = float(best[0]), float(best[1]), float(best[2])
    return r / float(card_w), cx, cy, r


def _lift_image(body_bgr: np.ndarray, thresholds: PatternThresholds) -> np.ndarray | None:
    """Band-passed LAB-L "lift" image of the body panel, normalized to u8.

    A small blur smears text strokes, a panel-scale blur estimates the type
    tint, and their difference isolates the ~10-20% lightness lift a watermark
    prints with. Shared by the lift-blob detector and the learned shape
    classifier so training and inference see identical inputs."""
    h, w = body_bgr.shape[:2]
    if h < 24 or w < 24:
        return None
    tw = thresholds.wm_work_width
    th = max(12, round(h * tw / w))
    small = cv2.resize(body_bgr, (tw, th), interpolation=cv2.INTER_AREA)
    lab_l = cv2.cvtColor(small, cv2.COLOR_BGR2LAB)[:, :, 0].astype(np.float32)
    sigma_text = max(1.0, thresholds.wm_text_sigma_frac * tw)
    sigma_bg = max(sigma_text + 1.0, thresholds.wm_bg_sigma_frac * tw)
    smooth = cv2.GaussianBlur(lab_l, (0, 0), sigma_text)  # text smeared away
    background = cv2.GaussianBlur(lab_l, (0, 0), sigma_bg)  # ≈ panel-scale tint level
    lift = np.clip(smooth - background, 0.0, None)  # brighter-than-local = watermark
    if float(lift.max()) < 1e-3:
        return None
    return np.clip(lift / lift.max() * 255.0, 0, 255).astype(np.uint8)


def watermark_shape_crop(body_bgr: np.ndarray, thresholds: PatternThresholds = None) -> np.ndarray | None:
    """Canonical input for the learned watermark-shape classifier: the central
    square of the lift image, resized to ``shape_crop_size``. Public so the
    training script and inference share one extraction path."""
    thresholds = thresholds or DEFAULT_THRESHOLDS
    lift = _lift_image(body_bgr, thresholds)
    if lift is None:
        return None
    th, tw = lift.shape
    side = min(th, tw)
    x0 = (tw - side) // 2
    y0 = (th - side) // 2
    crop = lift[y0 : y0 + side, x0 : x0 + side]
    size = thresholds.shape_crop_size
    return cv2.resize(crop, (size, size), interpolation=cv2.INTER_AREA)


_HOG: cv2.HOGDescriptor | None = None


def _hog_features(crop: np.ndarray) -> np.ndarray:
    """HOG feature vector of a shape crop (cv2 HOGDescriptor, cached)."""
    global _HOG
    if _HOG is None:
        s = crop.shape[0]
        _HOG = cv2.HOGDescriptor((s, s), (16, 16), (8, 8), (8, 8), 9)
    return _HOG.compute(crop).reshape(-1).astype(np.float32)


_SHAPE_MODEL: tuple[list[str], np.ndarray] | bool | None = False  # False = not loaded yet


def _load_shape_model() -> tuple[list[str], np.ndarray] | None:
    """``(classes, unit centroids)`` from the trained model, or None.

    Trained by ``scripts/train_watermark_shape.py`` (cv2-HOG features, one
    L2-normalized centroid per class). Cached; missing/corrupt file = None
    (shape simply abstains)."""
    global _SHAPE_MODEL
    if _SHAPE_MODEL is False:
        try:
            from app.config import shipped_data_path

            data = np.load(shipped_data_path("watermark_shape_model.npz"), allow_pickle=False)
            classes = [str(c) for c in data["classes"]]
            centroids = data["centroids"].astype(np.float32)
            norms = np.linalg.norm(centroids, axis=1, keepdims=True)
            _SHAPE_MODEL = (classes, centroids / np.maximum(norms, 1e-9))
        except Exception:
            _SHAPE_MODEL = None
    return _SHAPE_MODEL or None


def _classify_shape_learned(body_bgr: np.ndarray, thresholds: PatternThresholds) -> tuple[str | None, float]:
    """``(shape, margin)`` from the nearest-centroid model, or ``(None, 0)``.

    Margin is top1-vs-top2 cosine-similarity gap; below ``shape_margin_min``
    the prediction is discarded (abstain beats a coin flip)."""
    model = _load_shape_model()
    if model is None:
        return None, 0.0
    crop = watermark_shape_crop(body_bgr, thresholds)
    if crop is None:
        return None, 0.0
    feats = _hog_features(crop)
    feats = feats / max(float(np.linalg.norm(feats)), 1e-9)
    classes, centroids = model
    sims = centroids @ feats
    order = np.argsort(sims)[::-1]
    margin = float(sims[order[0]] - sims[order[1]]) if len(sims) > 1 else float(sims[order[0]])
    if margin < thresholds.shape_margin_min:
        return None, margin
    return classes[int(order[0])], margin


def _detect_watermark(body_bgr: np.ndarray, thresholds: PatternThresholds) -> _WatermarkHit:
    """Centred giant low-contrast lightness watermark on the body panel (lift blob).

    Band-pass the LAB-L channel (smear text, subtract a panel-scale blur so the
    type tint drops out), Otsu-threshold the positive lift, close, and take the
    largest blob. A watermark is a big *compact*, *centred* blob (width ≥ 35%
    panel, area ≥ 12%, well-filled bbox, centroid mid-panel): the sparse SV
    pinwheel ring fails the extent gate and a classic holo's top-edge glare/bleed
    blob fails the centrality gate. Circular ball watermarks are additionally
    covered by :func:`_body_big_circle` in the caller.
    """
    empty = _WatermarkHit(False, None, False, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    h, w = body_bgr.shape[:2]
    if h < 24 or w < 24:
        return empty

    lift_u8 = _lift_image(body_bgr, thresholds)
    if lift_u8 is None:
        return empty
    th, tw = lift_u8.shape
    _, mask = cv2.threshold(lift_u8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    k = max(3, int(thresholds.wm_close_frac * tw) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    comp = _largest_component(mask)
    if comp is None:
        return empty
    comp_mask, area, (_bx, by, bw, bh) = comp

    panel_area = float(th * tw)
    width_frac = bw / float(tw)
    area_frac = area / panel_area
    extent = area / float(max(1, bw * bh))
    centroid_frac = (by + bh / 2.0) / float(th)

    cnts, _ = cv2.findContours(comp_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    circularity = aspect = rect_fill = 0.0
    if cnts:
        cnt = max(cnts, key=cv2.contourArea)
        c_area = float(cv2.contourArea(cnt))
        perim = float(cv2.arcLength(cnt, True))
        if perim > 0:
            circularity = float(np.clip(4.0 * np.pi * c_area / (perim * perim), 0.0, 1.0))
        (_c, (rw, rh), _a) = cv2.minAreaRect(cnt)
        if min(rw, rh) > 0:
            aspect = float(max(rw, rh) / min(rw, rh))
            rect_fill = float(np.clip(c_area / (rw * rh), 0.0, 1.0))

    present = (
        thresholds.wm_width_min <= width_frac <= thresholds.wm_width_max
        and area_frac >= thresholds.wm_area_min
        and extent >= thresholds.wm_extent_min
        and thresholds.wm_center_lo <= centroid_frac <= thresholds.wm_center_hi
    )
    if not present:
        return _WatermarkHit(False, None, False, width_frac, area_frac, extent, circularity, aspect, rect_fill)

    shape, undecided = _classify_watermark_shape(circularity, aspect, thresholds)
    return _WatermarkHit(True, shape, undecided, width_frac, area_frac, extent, circularity, aspect, rect_fill)


def _classify_watermark_shape(
    circularity: float, aspect: float, thresholds: PatternThresholds
) -> tuple[str | None, bool]:
    """Ball vs Team-Rocket "R" vs energy-glyph from the watermark component shape.

    Circular + roughly square ⇒ ball; elongated ⇒ angular "R"; round-organic ⇒
    energy glyph. A circularity that sits on the ball cutoff is genuinely
    ambiguous → return (None, undecided=True).
    """
    lo = thresholds.wm_circ_ball - thresholds.wm_undecided_band
    hi = thresholds.wm_circ_ball + thresholds.wm_undecided_band
    if circularity >= thresholds.wm_circ_ball and aspect <= thresholds.wm_ball_aspect_max:
        return "ball", False
    if aspect >= thresholds.wm_r_aspect_min:
        return "letter_r", False
    if lo <= circularity <= hi:  # near the ball boundary but not clearly elongated
        return None, True
    if circularity >= thresholds.wm_glyph_circ_min:
        return "energy_glyph", False
    return None, True


# ---------------------------------------------------------------------------
# Stage 2 detector 2 — tiled motif / SV mosaic
# ---------------------------------------------------------------------------


def _autocorr_peak(panel_bgr: np.ndarray, card_w: int, thresholds: PatternThresholds) -> tuple[float, float]:
    """Strongest off-centre 2-D autocorrelation peak of the local-normalized panel.

    Returns ``(peak, lag_frac)`` where ``peak`` is normalized to the zero-lag
    autocorrelation (1.0) and ``lag_frac`` is the peak's distance from centre as a
    fraction of card width. A periodic tiling produces a strong peak at the tile
    pitch; matte / single-blob panels do not.
    """
    h, w = panel_bgr.shape[:2]
    if min(h, w) < 32:
        return 0.0, 0.0
    tw = thresholds.tile_work_width
    scale = tw / float(w)
    small = cv2.resize(panel_bgr, (tw, max(16, round(h * scale))), interpolation=cv2.INTER_AREA)
    gray = _to_gray(small)
    sigma = max(1.0, thresholds.tile_norm_sigma_frac * tw)
    norm = gray - cv2.GaussianBlur(gray, (0, 0), sigma)
    # A flat/near-flat panel has negligible high-pass energy; its normalized
    # autocorrelation is a degenerate ~1.0 everywhere. Reject it up front so a
    # matte card never reads as tiled.
    if float(norm.std()) < 0.75:
        return 0.0, 0.0
    sh, sw = norm.shape
    norm = norm * np.hanning(sh)[:, None] * np.hanning(sw)[None, :]  # window kills wrap-around

    spectrum = np.fft.fft2(norm)
    ac = np.fft.fftshift(np.real(np.fft.ifft2(spectrum * np.conj(spectrum))))
    cy, cx = sh // 2, sw // 2
    center = float(ac[cy, cx])
    if center <= 0:
        return 0.0, 0.0
    ac = ac / center

    yy, xx = np.mgrid[0:sh, 0:sw]
    r_card_frac = np.sqrt((yy - cy) ** 2 + (xx - cx) ** 2) / scale / float(card_w)
    annulus = (r_card_frac >= thresholds.tile_lag_min_frac) & (r_card_frac <= thresholds.tile_lag_max_frac)
    if not annulus.any():
        return 0.0, 0.0
    masked = np.where(annulus, ac, -np.inf)
    flat_idx = int(np.argmax(masked))
    peak = float(masked.flat[flat_idx])
    lag_frac = float(r_card_frac.flat[flat_idx])
    return max(0.0, peak), lag_frac


def _circle_cues(panel_bgr: np.ndarray, card_w: int, thresholds: PatternThresholds) -> tuple[int, bool]:
    """``(small_ball_tile_count, big_pinwheel_present)`` via Hough circles.

    Circular ball tiles (Black Bolt / White Flare) yield many small circles; the
    SV reverse's single large pinwheel ring yields one big circle.
    """
    gray = cv2.cvtColor(panel_bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.medianBlur(gray, 5)

    min_rs = max(4, int(thresholds.tile_small_min_r_frac * card_w))
    max_rs = max(min_rs + 2, int(thresholds.tile_small_max_r_frac * card_w))
    small = cv2.HoughCircles(
        gray,
        cv2.HOUGH_GRADIENT,
        dp=1.2,
        minDist=max(8.0, 0.05 * card_w),
        param1=110,
        param2=30,
        minRadius=min_rs,
        maxRadius=max_rs,
    )
    small_count = 0 if small is None else int(small.shape[1])

    min_rb = max(max_rs + 2, int(thresholds.tile_big_r_frac * card_w))
    max_rb = max(min_rb + 2, int(0.34 * card_w))
    big = cv2.HoughCircles(
        gray,
        cv2.HOUGH_GRADIENT,
        dp=1.4,
        minDist=max(20.0, 0.5 * card_w),
        param1=110,
        param2=44,
        minRadius=min_rb,
        maxRadius=max_rb,
    )
    big_present = big is not None and big.shape[1] > 0
    return small_count, big_present


# ---------------------------------------------------------------------------
# Stage 2 detector 3 — speckle / facet
# ---------------------------------------------------------------------------


def _speckle_density(region_bgr: np.ndarray, card_w: int, thresholds: PatternThresholds) -> float:
    """Density of tiny bright dots (per 1000 region px) — the cosmos signature."""
    h, w = region_bgr.shape[:2]
    if h < 8 or w < 8:
        return 0.0
    gray = _to_gray(region_bgr)
    sigma = max(1.0, thresholds.speckle_bg_sigma_frac * card_w)
    hp = gray - cv2.GaussianBlur(gray, (0, 0), sigma)
    thr = float(hp.mean() + thresholds.speckle_k * hp.std())
    spots = (hp > thr).astype(np.uint8)
    if spots.sum() == 0:
        return 0.0
    _n, _labels, stats, _ = cv2.connectedComponentsWithStats(spots, 8)
    max_area = (thresholds.speckle_max_diam_frac * card_w) ** 2
    small = int(np.count_nonzero((stats[1:, cv2.CC_STAT_AREA] >= 1) & (stats[1:, cv2.CC_STAT_AREA] <= max_area)))
    return small / float(h * w) * 1000.0


def _facet_line_count(card_bgr: np.ndarray, card_w: int, thresholds: PatternThresholds) -> int:
    """Number of long *diagonal* straight edge segments (cracked-ice facets).

    Card structure — the frame, the artwork box, the panel dividers — is
    axis-aligned, so only non-axis-aligned long segments are counted; cracked-ice
    facets are polygons whose edges run at many angles.
    """
    h, w = card_bgr.shape[:2]
    inset = thresholds.facet_inset_frac
    y0, y1 = int(inset * h), int((1 - inset) * h)
    x0, x1 = int(inset * w), int((1 - inset) * w)
    inner = card_bgr[y0:y1, x0:x1]
    if inner.shape[0] < 16 or inner.shape[1] < 16:
        return 0
    # Downsample before edge detection: at native resolution the foil grain fires
    # Canny everywhere and Hough bridges the fragments into spurious long lines.
    fw = thresholds.facet_work_width
    scale = fw / float(inner.shape[1])
    inner = cv2.resize(inner, (fw, max(16, round(inner.shape[0] * scale))), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(inner, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, int(thresholds.facet_canny_lo), int(thresholds.facet_canny_hi))
    min_len = thresholds.facet_min_len_frac * fw
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=50, minLineLength=int(min_len), maxLineGap=3)
    if lines is None:
        return 0
    count = 0
    for x1p, y1p, x2p, y2p in lines[:, 0, :]:
        length = float(np.hypot(x2p - x1p, y2p - y1p))
        if length < min_len:
            continue
        angle = abs(np.degrees(np.arctan2(y2p - y1p, x2p - x1p))) % 180.0
        off_axis = min(angle, abs(angle - 90.0), abs(angle - 180.0))
        if off_axis >= thresholds.facet_diag_min_deg:
            count += 1
    return count


# ---------------------------------------------------------------------------
# Stage 2 detector 4 — whole-card directional etch
# ---------------------------------------------------------------------------


def _directional_concentration(card_bgr: np.ndarray) -> float:
    """Fraction of gradient-magnitude energy in the single dominant orientation bin.

    A whole-card etch (PRE balls, ex holo) has streaks along one axis → energy
    concentrates in one orientation; ordinary print does not.
    """
    gray = _to_gray(card_bgr)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy)
    if float(mag.sum()) <= 0:
        return 0.0
    ang = (np.degrees(np.arctan2(gy, gx)) % 180.0).astype(np.float32)
    bins = 18
    hist, _ = np.histogram(ang, bins=bins, range=(0.0, 180.0), weights=mag)
    total = float(hist.sum())
    if total <= 0:
        return 0.0
    return float(hist.max() / total)


# ---------------------------------------------------------------------------
# top-level entry
# ---------------------------------------------------------------------------


def _topology(art_foil: float, body_foil: float, border_foil: float, thresholds: PatternThresholds) -> str:
    body_high = body_foil >= thresholds.body_foil_high
    border_high = border_foil >= thresholds.border_foil_high
    art_high = art_foil >= thresholds.art_foil_high
    if body_high and border_high:
        return "whole_card"
    if body_high:
        return "body_only"
    if art_high:
        return "artwork_only"
    return "none"


def analyze_pattern(
    front_image: Image.Image, thresholds: PatternThresholds = DEFAULT_THRESHOLDS
) -> PatternResult | None:
    """Report the foil pattern physically printed on a card FRONT (suggest-only).

    Returns a :class:`PatternResult` describing the foil topology, motif family,
    and raw metrics, or ``None`` when there is no usable card front (no card-shaped
    crop, or no colourful illustration to measure). Never raises, never names a
    finish, never inspects candidate finishes — the decision is a later stage.
    """
    try:
        isolated = _isolate_card(front_image, _FINISH_THRESHOLDS)
        if isolated is None:
            return None
        card_bgr, flags = isolated
        card_h, card_w = card_bgr.shape[:2]

        art_stats = _region_stats(_region(card_bgr, thresholds.artwork_region), _FINISH_THRESHOLDS)
        # No colourful illustration ⇒ blank / bed / garbage, nothing to measure.
        if art_stats.mean_saturation < thresholds.min_artwork_saturation:
            return None

        body_bgr = _region(card_bgr, thresholds.body_region)
        body_stats = _region_stats(body_bgr, _FINISH_THRESHOLDS)

        art_foil = _foil_score(art_stats, _FINISH_THRESHOLDS)
        body_foil = _foil_score(body_stats, _FINISH_THRESHOLDS)
        border_foil = _border_foil(card_bgr, thresholds)
        topology = _topology(art_foil, body_foil, border_foil, thresholds)

        # ---- Stage 2 motif detectors ----
        # Giant watermark: a big ball circle (robust) OR a centred angular/organic
        # lift blob (Team-Rocket "R", energy glyph).
        wm = _detect_watermark(body_bgr, thresholds)
        ball_radius, _ball_cx, _ball_cy, _ball_r_px = _body_big_circle(body_bgr, card_w, thresholds)
        circle_present = ball_radius >= thresholds.wm_ball_min_r_frac
        wm_present = wm.present or circle_present

        peak, lag_frac = _autocorr_peak(body_bgr, card_w, thresholds)
        small_circles, sv_pinwheel = _circle_cues(body_bgr, card_w, thresholds)
        tiling = peak >= thresholds.tile_peak_min

        border_strip = card_bgr[int((1 - thresholds.border_outer_frac) * card_h) :, :]
        border_l = float(np.median(cv2.cvtColor(border_strip, cv2.COLOR_BGR2LAB)[:, :, 0]))
        border_speckle = _speckle_density(border_strip, card_w, thresholds)
        body_speckle = _speckle_density(body_bgr, card_w, thresholds)
        # Cosmos = bright dots over DARK border ink. Flat mirror-foil grain also
        # yields small bright spots, but on a bright foil border — so border
        # speckle only counts when the border is dark, and body-only speckle
        # (full-bleed cosmos energies) needs a stricter floor.
        speckle = 0.0
        if border_l <= thresholds.speckle_border_l_max:
            speckle = max(border_speckle, body_speckle)
        elif body_speckle >= thresholds.speckle_body_density_min:
            speckle = body_speckle
        facet_lines = _facet_line_count(card_bgr, card_w, thresholds)
        directional = _directional_concentration(card_bgr)

        # ---- family decision by priority ----
        watermark_shape: str | None = None
        family = "none"
        metrics_shape_margin = 0.0
        if wm_present:
            family = "giant_watermark"
            # Shape naming is delegated wholesale to the learned classifier
            # (see PatternThresholds docstring): lift-blob geometry misnames
            # real scans in both directions (ball lift blobs read elongated
            # when Otsu merges ball+text and fake a "letter_r"; round glyphs
            # fake a ball). The blob's raw shape stats stay in metrics.
            watermark_shape, shape_margin = _classify_shape_learned(body_bgr, thresholds)
            metrics_shape_margin = shape_margin
            if watermark_shape is None:
                flags.append("watermark_shape_undecided")
            else:
                flags.append("watermark_shape_model")
        elif tiling:
            # Circular ball tiles (many small Hough circles) ⇒ tiled; a periodic
            # but non-circular glyph mosaic ⇒ sv_mosaic. The SV pinwheel cue is
            # recorded in metrics but not gated on here — a dense grid of ball
            # tiles can itself vote a spurious large circle.
            if small_circles >= thresholds.tile_small_count_min:
                family = "tiled"
            else:
                family = "sv_mosaic"
        elif facet_lines >= thresholds.facet_min_count:
            family = "facet"
        elif speckle >= thresholds.speckle_density_min:
            family = "speckle"
        elif topology == "whole_card" and directional >= thresholds.etch_dir_concentration_min:
            family = "whole_card_etch"

        metrics: dict[str, float] = {
            "art_foil": round(art_foil, 4),
            "body_foil": round(body_foil, 4),
            "border_foil": round(border_foil, 4),
            "wm_width_frac": round(wm.width_frac, 4),
            "wm_area_frac": round(wm.area_frac, 4),
            "wm_extent": round(wm.extent, 4),
            "wm_circularity": round(wm.circularity, 4),
            "wm_aspect": round(wm.aspect, 4),
            "wm_rect_fill": round(wm.rect_fill, 4),
            "ball_radius_frac": round(ball_radius, 4),
            "border_l": round(border_l, 4),
            "shape_margin": round(metrics_shape_margin, 4),
            "autocorr_peak": round(peak, 4),
            "autocorr_lag_frac": round(lag_frac, 4),
            "small_circles": float(small_circles),
            "sv_pinwheel": 1.0 if sv_pinwheel else 0.0,
            "speckle_density": round(speckle, 4),
            "facet_lines": float(facet_lines),
            "directional_energy": round(directional, 4),
        }
        return PatternResult(
            family=family, watermark_shape=watermark_shape, topology=topology, metrics=metrics, flags=flags
        )
    except Exception:
        # Suggest-only: never raise into callers.
        logger.warning("pattern estimation failed", exc_info=True)
        return None
