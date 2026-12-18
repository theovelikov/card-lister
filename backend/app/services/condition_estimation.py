"""CV-based card-condition estimator (BACK-of-card analysis).

Real Pokemon card backs are NOT uniformly blue: only a solid dark-blue BORDER
ring (~4-7% of the card width) frames a bright, chroma-neutral white/gray swirl
interior (median L ~190+, a/b ~128 on real scans).  Physical wear shows as
*whitening* of that blue border: bright near-neutral pixels where the ink layer
has abraded away.  This module therefore uses the border ring — not the
interior — as its reference region, measures whitening along the edges and in
the (rounded) corners, detects border-crossing crease streaks, and rolls the
signals into a wear score and a suggested grade (NM/LP/MP/HP/DMG).

This is **suggest-only**.  It never blocks a listing or overrides a human; it
just proposes a starting condition.  Every numeric knob lives on
``EstimatorThresholds`` and is expected to be recalibrated against a labelled
sample by ``scripts/calibrate_condition_estimator.py`` — the defaults here are
tuned on a real full-res back scan, not ground truth.

Robustness notes:
  * Wear is measured as EROSION OF THE BLUE BORDER, not as "white pixels at
    fixed positions".  Card extraction warps the crop boundary by up to ~10px,
    and whitened wear at the physical edge is the same bright-neutral color as
    a light scan bed — fixed-geometry bands cannot tell them apart.  The
    border→interior transition, by contrast, is a sharp blue→bright edge that
    survives warp offset, so every measurement is anchored there: per side we
    locate the blue border run, take the deepest side (floored at a nominal
    depth) as the canonical border depth, and report each side's mean shortfall
    of blue as its wear ratio.  Anything that ate the blue — abrasion, dirt,
    tape — counts; bed and brightness shifts do not.
  * Card crops are chosen from several candidates (contour extraction, the
    raw image, an inset crop): contour extraction locks onto the border's
    INNER rectangle when the input is already card-tight, which would silently
    erase the wear signal.  The candidate whose ring looks most like a uniform
    blue border wins.
  * Corner wedges are anchored at the ESTIMATED outer rectangle (inner border
    boundary minus canonical depth) and masked to the card's rounded-corner
    arc, so neither the scan bed showing through the arc nor the bright
    neutral interior reads as fake corner wear.
  * Sleeve/glare produces uniform whitened streaks; the sleeve guard flags it
    and suppresses the crease detector (glare streaks fake creases).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

from app.config import shipped_data_path
from app.models.card import ConditionEstimate, ConditionMetrics
from app.services.preprocessing import (
    ASPECT_TOLERANCE,
    POKEMON_CARD_ASPECT,
    detect_card_border_insets,
    extract_card_from_scan,
    pil_to_cv2,
)

logger = logging.getLogger(__name__)

# OpenCV 8-bit LAB neutral point for the a/b chroma axes.
_LAB_NEUTRAL = 128.0


@dataclass(frozen=True)
class EstimatorThresholds:
    """All tunable knobs for :func:`estimate_condition`.

    Recalibrated by ``scripts/calibrate_condition_estimator.py`` against a
    labelled sample; treat the defaults as a reasonable starting point only.
    """

    # Blue-pixel classification. blue_b_max is the COARSE gate (OpenCV LAB
    # b < blue_b_max) used to find the border at all; the working mask is
    # then refined adaptively to the border's own measured b + blue_b_margin,
    # because the swirl interior contains light-blue streaks (b ~100-125)
    # that the coarse gate would count as border. The real card-back gate is
    # _locate_border: fronts and garbage have no blue border runs.
    blue_b_max: float = 120.0
    blue_b_margin: float = 14.0

    # Sanity-ring depth (candidate selection only), as a fraction of the
    # perpendicular dimension; edge_band_inner skips the outermost sliver.
    border_frac: float = 0.05
    edge_band_inner: float = 0.006

    # Border localization: a row/col belongs to the border run when at least
    # blue_run_frac of its central span is blue; the located depth must be
    # plausible, and the canonical depth is floored at nominal_border_frac so
    # uniformly-worn borders don't normalize their own wear away.
    blue_run_frac: float = 0.5
    border_min_depth_frac: float = 0.012
    border_max_depth_frac: float = 0.15
    nominal_border_frac: float = 0.05

    # Edge wear separation: localized wear is measured per column against a
    # ROBUST LINEAR TREND of the side's blue-depth profile (outlier-rejecting
    # polyfit).  A card sitting slightly rotated on the scanner glass gives
    # every side a linear depth gradient; measuring against a constant
    # reference (the old edge_ref_percentile scheme) read that gradient as
    # 5-15% "wear" on clean cards — enough to cross the LP cutoff on
    # thin-border prints (Box1-28 Luvdisc, 2026-07-16).  The trend absorbs
    # skew while local damage still shows as negative residual; trend-fit
    # outlier rejection keeps broad real wear from flattening itself.
    # edge_ref_percentile is retained as the fallback when the trend fit is
    # degenerate (too few healthy columns).
    edge_ref_percentile: float = 90.0
    edge_trend_mad_k: float = 3.0
    edge_cut_margin_px: float = 2.0

    # Corner probes: nominal rounded-corner radius as a fraction of card
    # width (sizes the probe window only — the metric itself is radius-
    # independent) and the worn threshold on the probe's eroded-blue fraction.
    corner_radius_frac: float = 0.05
    corner_worn_ratio: float = 0.10

    # Corner-notch consensus probe: each corner window of the blue mask is
    # mirror-aligned and compared against the median of the OTHER three
    # corners; a chip/lift notch shows as a COMPACT blob of missing blue
    # (distance-transform thickness of several px), while skew/die-cut
    # misalignment shows as thin slivers along the arc (thickness ~1-2px).
    # Measured on Box1-28 raw backs (2026-07-16): clean-mass worst-corner
    # thickness median 1.0 / p99 3.3 / max 4.8 px; a user-confirmed corner
    # lift (Box5-27 Charizard) reads 5.1.  Separation from die-cut variance
    # is ~1 clean card per 200 at the score threshold, so the score
    # contribution is deliberately modest and the flag fires earlier —
    # `corner_notch` marks the card for a human/vision eyeball, same
    # philosophy as `possible_crease`.
    notch_flag_px: float = 3.5
    notch_score_px: float = 4.5
    notch_full_px: float = 8.0
    w_notch: float = 0.04

    # Border scuff: an abraded ("sandpapered") back keeps passing the blue
    # b-channel gate — the ink is thinned, not removed — so erosion metrics
    # read it as clean. Scuff instead shows as MOTTLING: border-band blue
    # pixels far brighter than the band's own L median. Per side the metric
    # is the fraction of band pixels ≥ scuff_l_delta above the side median
    # (self-normalizing across scan brightness); the card value blends the
    # worst side with the four-side mean. Calibrated 2026-07-16 on Box5-27
    # user grades + 353 Box1-28/5-27 backs: labeled-NM backs ≤0.006, clean
    # mass median 0.011 / p75 0.017 (print + scan noise), user-graded MP
    # Charizard 0.041, eyeball-confirmed scuffed tail 0.030-0.047. The flag
    # fires below the score floor (Scyther-class light scuff, 0.023 — same
    # eyeball-me philosophy as corner_notch).
    scuff_l_delta: float = 20.0
    scuff_flag: float = 0.022
    scuff_floor: float = 0.020
    scuff_full: float = 0.045
    w_scuff: float = 0.04

    # Crease: a NARROW run of near-total border erosion (per-column wear above
    # cross_frac) whose neighborhood is otherwise quiet — unlike edge wear,
    # which erodes broadly.  Interior detection is impossible (the swirl is
    # bright and neutral by design).
    crease_cross_frac: float = 0.7
    crease_max_width_frac: float = 0.02
    crease_neighbor_max: float = 0.25

    # Per-side wear aggregation: mean whitening alone washes localized damage
    # out (an HP back with deep border creases averaged to a clean-card mean),
    # so each side's ratio blends its mean with a high percentile of the
    # per-column wear profile. The deep term uses deep_max_percentile rather
    # than the raw max: single-column spikes (dust, border jpeg noise) hit
    # max 0.4-0.7 on clean backs while real damage is always several columns
    # wide (HP backs p99 0.16-0.20 vs clean <=0.10).
    edge_deep_percentile: float = 95.0
    edge_deep_weight: float = 0.5
    deep_max_percentile: float = 99.0

    # Composite score weights. w_deep scores the per-side profile MAXIMA
    # (deepest localized border erosion — separates crease/ding damage from
    # uniform scan noise); w_interior grades the reference-diff interior line
    # damage (merged marks; replaces the old fixed floor-at-MP behavior).
    # Tuned 2026-07-16 on user-graded Box5-27 backs + 177 raw NM-labeled
    # negatives (sub-NM inventory labels have no surviving raw scans).
    w_edge: float = 0.30
    w_corner: float = 0.35
    w_crease: float = 0.10
    w_deep: float = 0.25
    w_interior: float = 0.05

    # Interior line grading: marks below the noise gate contribute nothing
    # (single short scanner-fiber/print artifacts), then contribution scales
    # with total merged line length up to interior_len_cap card-widths.
    interior_min_lines: int = 2
    interior_min_len: float = 0.6
    interior_len_cap: float = 1.5

    # Score -> condition cutoffs (higher score = worse). Recalibrated
    # 2026-07-16 (second pass) after edge detrending + corner-notch signal:
    # Box1-28 raw NM mass sits at median 1.9 / p99 3.0 / max 4.0 (the 4.0 is
    # a vision-verified clean card whose die-cut corner trips the notch
    # probe — cutoff_lp sits just above it); the user-confirmed corner-lift
    # LP back scores 4.65.
    # KNOWN LIMITS: LP/MP cards whose wear is front-side (holo scuffs,
    # silvering, corner-tip whitening — e.g. Box1-28 Morpeko, user-graded MP
    # on a back that reads clean) score inside the NM band — a back-only
    # estimator cannot see them; scanner-glass hairlines still read as
    # border-crossing creases (guard measured inseparable — clean the glass,
    # the possible_crease flag marks the cards to eyeball).
    cutoff_lp: float = 4.2
    cutoff_mp: float = 5.0
    cutoff_hp: float = 6.0
    cutoff_dmg: float = 25.0

    # Sleeve guard: >=3 edges uniformly "worn" means plastic sleeve edge, not
    # wear. (An interior specular/glare check was tried and removed: the
    # back's swirl is naturally near-white, so interior highlights are
    # indistinguishable from sleeve glare and flagged ~90% of clean cards.)
    sleeve_uniform_ratio: float = 0.30

    # Working resolution for analysis.
    working_height: int = 800


DEFAULT_THRESHOLDS = EstimatorThresholds()

# Learned back-wear model (data/back_wear_model.npz): a 2-feature logistic
# (border L-std + scuff median) that separates a worn back from a clean one.
# The geometric ladder above is blind to the dominant real-world LP wear mode —
# LIGHT, BROAD border whitening that leaves blue depth and corner blue intact
# (so edge/corner/deep all read ~0) but mottles the border's brightness. No
# single hand-metric separates it (measured dead across border/corner whitening,
# scuff, crease-Hough, corner-ring probes), yet the two-feature fit reaches
# CV AUC 0.86 on box1-28 and HOLDS at 0.90 on a held-out second scanner batch
# (box5-27) — the signal is physical wear, not a per-scanner artifact. Trained
# by scripts/train_back_wear.py; retrain/extend when new labeled boxes land.
# Sentinel distinguishes "not yet loaded" from "loaded, file absent (None)".
_UNLOADED: object = object()
_back_wear_model: object = _UNLOADED


def _load_back_wear_model() -> dict | None:
    """Lazy-load the back-wear logistic. Returns its arrays + threshold, or
    ``None`` when the file is absent/unreadable (the estimator then falls back
    to the geometric ladder — suggest-only, so a missing model just means no
    light-wear rescue)."""
    global _back_wear_model
    if _back_wear_model is _UNLOADED:
        try:
            z = np.load(shipped_data_path("back_wear_model.npz"), allow_pickle=False)
            _back_wear_model = {
                "w": z["w"].astype(np.float64),
                "mu": z["mu"].astype(np.float64),
                "sd": z["sd"].astype(np.float64),
                "threshold": float(z["threshold"]),
            }
        except Exception:
            _back_wear_model = None
    return _back_wear_model if isinstance(_back_wear_model, dict) else None


def _border_lstd(
    lab: np.ndarray, views: dict[str, np.ndarray], starts: dict[str, int], inner_ends: dict[str, int]
) -> float:
    """Mean over sides of the L standard deviation within the blue border band.

    Physical abrasion whitens the border unevenly, scattering the band's
    brightness (worn std ~7-8) where a clean border is uniform (~6). This is the
    learned model's dominant feature — it sees the light broad whitening the
    erosion/corner metrics are structurally blind to. Columns are trimmed to the
    central 76% so rounded-corner arcs and bed margins stay out of the band."""
    L = lab[:, :, 0].astype(np.float32)
    l_views = {"top": L, "bottom": L[::-1], "left": L.T, "right": L[:, ::-1].T}
    stds: list[float] = []
    for side, blue_view in views.items():
        start, end = starts[side], inner_ends[side]
        length = blue_view.shape[1]
        lo, hi = int(0.12 * length), int(0.88 * length)
        band = l_views[side][start:end, lo:hi]
        band_blue = blue_view[start:end, lo:hi]
        px = band[band_blue]
        if px.size >= 50:
            stds.append(float(px.std()))
    return float(np.mean(stds)) if stds else 0.0


def _back_wear_prob(border_lstd: float, scuff_median: float) -> float | None:
    """P(worn) from the learned logistic, or ``None`` when the model is absent.

    Feature order matches training: ``[border_lstd, scuff_median]``."""
    model = _load_back_wear_model()
    if model is None:
        return None
    x = (np.array([border_lstd, scuff_median], dtype=np.float64) - model["mu"]) / model["sd"]
    z = float(model["w"][0] + x @ model["w"][1:])
    return float(1.0 / (1.0 + np.exp(-z)))


def estimation_enabled() -> bool:
    """Whether condition estimation is turned on.

    Reads the ``condition_estimation`` setting as JSON ``{"enabled": bool}``.
    Defaults to ``True`` when the setting is missing or malformed (same
    read-and-fall-back pattern as the auto-refresher's ``refresher_settings``).
    """
    from app.db.settings_db import get_setting

    raw = get_setting("condition_estimation")
    if not raw:
        return True
    try:
        data = json.loads(raw)
        return bool(data.get("enabled", True))
    except (ValueError, TypeError, AttributeError):
        return True


def _condition_from_score(score: float, thresholds: EstimatorThresholds = DEFAULT_THRESHOLDS) -> str:
    """Map a composite wear score (0-100, higher = worse) to a grade ladder."""
    if score < thresholds.cutoff_lp:
        return "NM"
    if score < thresholds.cutoff_mp:
        return "LP"
    if score < thresholds.cutoff_hp:
        return "MP"
    if score < thresholds.cutoff_dmg:
        return "HP"
    return "DMG"


def _aspect_ok(w: int, h: int) -> bool:
    if min(w, h) < 2:
        return False
    aspect = min(w, h) / max(w, h)
    return abs(aspect - POKEMON_CARD_ASPECT) <= ASPECT_TOLERANCE


def _resize_working(card_bgr: np.ndarray, thresholds: EstimatorThresholds) -> np.ndarray:
    h, w = card_bgr.shape[:2]
    scale = thresholds.working_height / h
    new_w = max(1, round(w * scale))
    return cv2.resize(card_bgr, (new_w, thresholds.working_height), interpolation=cv2.INTER_AREA)


def _ring_mask(h: int, w: int, thresholds: EstimatorThresholds) -> np.ndarray:
    """Border-ring mask: four bands from edge_band_inner to border_frac inward."""
    inner, outer = thresholds.edge_band_inner, thresholds.border_frac
    mask = np.zeros((h, w), dtype=bool)
    mask[int(inner * h) : int(outer * h), :] = True
    mask[int((1 - outer) * h) : int((1 - inner) * h), :] = True
    mask[:, int(inner * w) : int(outer * w)] = True
    mask[:, int((1 - outer) * w) : int((1 - inner) * w)] = True
    return mask


def _ring_blue_stats(lab: np.ndarray, thresholds: EstimatorThresholds) -> tuple[float, float, float]:
    """``(blue_fraction, blue_median_L, blue_L_MAD)`` over the border ring.

    Blue pixels are LAB b < blue_b_max; the solid border is strongly blue
    (b ~76 measured on real scans) while scan beds and the neutral interior
    sit at b ~128 and card fronts (yellow border) at b > 128.
    """
    h, w = lab.shape[:2]
    ring = _ring_mask(h, w, thresholds)
    ring_l = lab[:, :, 0].astype(np.float32)[ring]
    ring_b = lab[:, :, 2].astype(np.float32)[ring]
    if ring_l.size == 0:
        return 0.0, 0.0, 0.0
    blue = ring_b < thresholds.blue_b_max
    blue_frac = float(blue.mean())
    if not blue.any():
        return blue_frac, 0.0, 0.0
    blue_l = ring_l[blue]
    median_l = float(np.median(blue_l))
    mad = float(np.median(np.abs(blue_l - median_l)))
    return blue_frac, median_l, mad


def _cut_side_count(views: dict[str, np.ndarray], inner_ends: dict[str, int], thresholds: EstimatorThresholds) -> int:
    """Number of sides whose blue border starts at the crop boundary — i.e.
    the crop cut into (or past) the physical card edge on that side."""
    count = 0
    for name, view in views.items():
        end = inner_ends[name]
        strip = view[:end, :]
        if strip.size == 0:
            count += 1
            continue
        any_blue = strip.any(axis=0)
        first_blue = np.where(any_blue, strip.argmax(axis=0), end)
        if float(np.median(first_blue)) <= thresholds.edge_cut_margin_px:
            count += 1
    return count


def _select_card(
    back_image: Image.Image, thresholds: EstimatorThresholds
) -> tuple[np.ndarray, np.ndarray, dict[str, np.ndarray], dict[str, int], int, list[str]] | None:
    """Pick the most trustworthy card crop and return its analysis inputs.

    Candidates: the contour extraction, the raw image (bed margins intact),
    and an inset crop.  Two extraction failure modes matter here: the contour
    can lock onto the border's INNER rectangle (erasing the border), and —
    critically — a whitened edge is the same bright-neutral color as a light
    scan bed, so the extractor crops AT the blue boundary and cuts the wear
    out of the image entirely.  Candidates are therefore ranked by fewest
    crop-cut sides first (a candidate that kept bed margins preserves the
    whitening as measurable), then by border-ring uniformity (MAD).

    Returns ``(lab, blue, views, inner_ends, canonical, flags)`` or ``None``
    when no candidate passes the aspect + blue-ring + border-location checks.
    """
    candidates: list[tuple[str, Image.Image]] = []

    extracted = extract_card_from_scan(back_image)
    # extract_card_from_scan returns the ORIGINAL object on failure (identity).
    if extracted is not back_image:
        candidates.append(("extracted", extracted))

    candidates.append(("original", back_image))

    top, right, bottom, left = detect_card_border_insets(back_image)
    if any(v > 0 for v in (top, right, bottom, left)):
        w, h = back_image.size
        box = (round(left * w), round(top * h), round(w - right * w), round(h - bottom * h))
        candidates.append(("inset", back_image.crop(box)))

    evaluated = []
    for name, pil_img in candidates:
        cw, ch = pil_img.size
        if not _aspect_ok(cw, ch):
            continue
        card_bgr = _resize_working(pil_to_cv2(pil_img), thresholds)
        lab = cv2.cvtColor(card_bgr, cv2.COLOR_BGR2LAB)
        # Ring stats feed the MAD tiebreak only. A blue-fraction rejection here
        # would knock out the raw-scan candidate (its ring lands on bed), yet
        # that candidate is often the only one that kept the whitening
        # measurable; _locate_border below is the real card-back gate (fronts
        # and garbage have no blue border runs).
        _blue_frac, _median_l, mad = _ring_blue_stats(lab, thresholds)
        blue = _adaptive_blue_mask(lab, thresholds)
        views = _oriented_views(blue)
        located = _locate_border(views, blue.shape[0], blue.shape[1], thresholds)
        if located is None:
            continue
        starts, inner_ends, canonical = located
        cuts = _cut_side_count(views, inner_ends, thresholds)
        evaluated.append((cuts, mad, name, lab, blue, views, starts, inner_ends, canonical))

    if not evaluated:
        return None

    cuts, _mad, name, lab, blue, views, starts, inner_ends, canonical = min(evaluated, key=lambda c: (c[0], c[1]))
    flags: list[str] = []
    if name != "extracted":
        flags.append("extraction_fallback")
    return lab, blue, views, starts, inner_ends, canonical, flags


def _adaptive_blue_mask(lab: np.ndarray, thresholds: EstimatorThresholds) -> np.ndarray:
    """Blue mask refined to the border's own measured b channel.

    Pass 1 finds the border with the coarse ``b < blue_b_max`` gate; pass 2
    samples the outermost border rows on each side, takes their median b, and
    reclassifies blue as ``b < border_b + blue_b_margin``.  Without this, the
    swirl interior's light-blue streaks count as border and the located depth
    runs ~3x too deep, drowning the wear signal in swirl noise.
    """
    b_chan = lab[:, :, 2].astype(np.float32)
    coarse = b_chan < thresholds.blue_b_max
    h, w = coarse.shape
    samples: list[np.ndarray] = []
    for view, b_view in zip(_oriented_views(coarse).values(), _oriented_views(b_chan).values(), strict=True):
        length = view.shape[1]
        central = view[:, int(0.25 * length) : int(0.75 * length)]
        frac = central.astype(np.float32).mean(axis=1)
        idx = np.where(frac >= 0.5)[0]
        if idx.size == 0:
            continue
        start = int(idx[0])
        depth = max(3, int(0.01 * min(h, w)))
        band = b_view[start : start + depth, int(0.25 * length) : int(0.75 * length)]
        band_coarse = central[start : start + depth, :]
        vals = band[band_coarse]
        if vals.size:
            samples.append(vals)
    if not samples:
        return coarse
    border_b = float(np.median(np.concatenate(samples)))
    refined_max = min(thresholds.blue_b_max, border_b + thresholds.blue_b_margin)
    return b_chan < refined_max


def _oriented_views(blue: np.ndarray) -> dict[str, np.ndarray]:
    """Per-side FULL-WIDTH views with axis 0 = outside-in depth, axis 1 =
    along the edge.  Along-edge trimming to the located card extent happens in
    :func:`_edge_wear` — a crop-relative span would land on the rounded-corner
    arcs whenever the crop retains bed margins."""
    return {
        "top": blue,
        "bottom": blue[::-1],
        "left": blue.T,
        "right": blue[:, ::-1].T,
    }


def _locate_border(
    views: dict[str, np.ndarray], h: int, w: int, thresholds: EstimatorThresholds
) -> tuple[dict[str, int], dict[str, int], int] | None:
    """Locate the blue border run on each side.

    Returns ``({side: start}, {side: inner_end}, canonical_depth)`` in pixels,
    all in the side's own outside-in coordinates, or ``None`` when any side
    has no plausible border run.  ``canonical_depth`` is the deepest side's
    blue run, floored at ``nominal_border_frac`` so a uniformly worn (or
    sleeved) border can't normalize its own wear away.  Print centering makes
    per-side depths genuinely unequal, so consumers must use per-side values
    where geometry matters (corner annuli) and canonical only as the wear
    reference.
    """
    min_dim = min(h, w)
    max_depth = thresholds.border_max_depth_frac * min_dim
    starts: dict[str, int] = {}
    inner_ends: dict[str, int] = {}
    depths: list[int] = []
    for name, view in views.items():
        # Frac profile over the central along-edge window only, so rounded
        # corners and bed margins can't dilute the border run.
        length = view.shape[1]
        central = view[:, int(0.25 * length) : int(0.75 * length)]
        frac = central.astype(np.float32).mean(axis=1)
        idx = np.where(frac >= thresholds.blue_run_frac)[0]
        if idx.size == 0 or idx[0] > max_depth:
            return None
        start = int(idx[0])
        after = np.where(frac[start:] < thresholds.blue_run_frac)[0]
        end = int(start + after[0]) if after.size else len(frac)
        if end > max_depth + start:
            end = start + int(max_depth)
        starts[name] = start
        inner_ends[name] = end
        depths.append(end - start)

    if max(depths) < thresholds.border_min_depth_frac * min_dim:
        return None
    canonical = max(max(depths), int(thresholds.nominal_border_frac * min_dim))
    canonical = min(canonical, int(thresholds.border_max_depth_frac * min_dim))
    return starts, inner_ends, max(canonical, 1)


def _depth_trend(depth: np.ndarray, mad_k: float) -> np.ndarray | None:
    """Robust linear trend of a per-column blue-depth profile.

    Two rounds of line fit + one-sided outlier rejection: columns falling
    well BELOW the line (worn) are dropped and the line refit on the healthy
    remainder, so broad damage cannot pull its own reference down.  Returns
    ``None`` when too few healthy columns survive to fit.
    """
    x = np.arange(depth.size, dtype=np.float32)
    ok = np.ones(depth.size, dtype=bool)
    for _ in range(2):
        if ok.sum() < 8:
            return None
        coef = np.polyfit(x[ok], depth[ok], 1)
        resid = depth - np.polyval(coef, x)
        mad = float(np.median(np.abs(resid[ok] - np.median(resid[ok])))) + 1e-3
        ok = resid > -mad_k * mad
    if ok.sum() < 8:
        return None
    return np.polyval(np.polyfit(x[ok], depth[ok], 1), x).astype(np.float32)


def _edge_wear(
    views: dict[str, np.ndarray],
    starts: dict[str, int],
    inner_ends: dict[str, int],
    canonical: int,
    thresholds: EstimatorThresholds,
) -> tuple[dict[str, float], dict[str, np.ndarray]]:
    """Per-side border erosion: per-column shortfall of blue depth vs a
    robust linear trend of the side's own profile (skew-immune), falling
    back to the side's healthiest columns (p-ref) when the fit degenerates.

    Deliberately LOCAL-only: a whole-side "uniform wear" term (side depth vs
    the deepest side) was tried and removed — it measures print centering,
    not wear (a clean card with a 25px top and 37px bottom border read as
    0.17 top wear).  Self-referencing each side also makes the metric immune
    to the extractor cropping into the border (a straight cut shortens every
    column equally).  Real edge wear is patchy and shows up as intra-side
    variation; perfectly uniform whitening is left to the corner probes and
    the sleeve guard.  Profiles are trimmed along the edge to the LOCATED
    card extent minus the rounded-corner radius, so bed margins and corner
    arcs never read as edge wear.  Also returns the trimmed per-position wear
    profiles for the crease detector.
    """
    h, w = views["top"].shape[0], views["left"].shape[0]
    top_out, bottom_out = starts["top"], starts["bottom"]
    left_out, right_out = starts["left"], starts["right"]
    card_w = max(1, w - left_out - right_out)
    margin = int(thresholds.corner_radius_frac * card_w) + max(2, canonical // 4)

    trims = {
        "top": (left_out + margin, w - right_out - margin),
        "bottom": (left_out + margin, w - right_out - margin),
        "left": (top_out + margin, h - bottom_out - margin),
        "right": (top_out + margin, h - bottom_out - margin),
    }

    ratios: dict[str, float] = {}
    profiles: dict[str, np.ndarray] = {}
    for name, view in views.items():
        end = inner_ends[name]
        lo, hi = trims[name]
        lo = max(0, lo)
        hi = min(view.shape[1], hi)
        strip = view[:end, lo:hi]
        n_pos = strip.shape[1]
        if n_pos == 0 or end == 0:
            profiles[name] = np.zeros(0, dtype=np.float32)
            ratios[name] = 0.0
            continue
        blue_depth = strip.sum(axis=0).astype(np.float32)
        d_ref = float(np.percentile(blue_depth, thresholds.edge_ref_percentile))
        if d_ref <= 0:
            profiles[name] = np.ones(n_pos, dtype=np.float32)
            ratios[name] = 1.0
            continue
        trend = _depth_trend(blue_depth, thresholds.edge_trend_mad_k)
        ref = np.maximum(trend, 1.0) if trend is not None else d_ref
        wear = np.clip(1.0 - blue_depth / ref, 0.0, 1.0)
        profiles[name] = wear
        ratios[name] = float(wear.mean())
    return ratios, profiles


def _corner_values(
    blue: np.ndarray,
    starts: dict[str, int],
    inner_ends: dict[str, int],
    thresholds: EstimatorThresholds,
) -> tuple[dict[str, float], int]:
    """Corner wear via diagonal border probes — rounded-corner-radius agnostic.

    From each corner of the located card rectangle, march a short 45-degree
    probe (a few parallel offsets averaged) toward the card center.  Whatever
    the actual rounded-corner radius, a clean corner crosses roughly one
    border-depth of blue along that ray; a worn corner has lost it.  The value
    is the shortfall of blue path length vs the corner's expected border depth
    (MIN of the two adjacent sides' located depths — print centering makes
    side depths unequal).  Scan bed before the arc and interior after the
    border are simply not blue and don't distort the count.
    """
    h, w = blue.shape
    depth = {name: max(2, inner_ends[name] - starts[name]) for name in starts}
    top_out, bottom_out = starts["top"], starts["bottom"]
    left_out, right_out = starts["left"], starts["right"]
    card_w = max(1, w - left_out - right_out)
    window = int(2.5 * max(thresholds.corner_radius_frac * card_w, max(depth.values()))) + 4

    # (origin row, origin col, row step, col step) per corner.
    probes = {
        "tl": (top_out, left_out, 1, 1),
        "tr": (top_out, w - 1 - right_out, 1, -1),
        "br": (h - 1 - bottom_out, w - 1 - right_out, -1, -1),
        "bl": (h - 1 - bottom_out, left_out, -1, 1),
    }
    corner_depths = {
        "tl": min(depth["top"], depth["left"]),
        "tr": min(depth["top"], depth["right"]),
        "br": min(depth["bottom"], depth["right"]),
        "bl": min(depth["bottom"], depth["left"]),
    }

    t = np.arange(window)
    values: dict[str, float] = {}
    for name, (row0, col0, dr, dc) in probes.items():
        hits = np.zeros(window, dtype=np.float32)
        n_off = 0
        # Parallel offsets perpendicular to the diagonal (offsetting along one
        # axis is a good small-angle approximation at this scale).
        for off in (-2, -1, 0, 1, 2):
            rows = row0 + t * dr
            cols = col0 + t * dc + off
            valid = (rows >= 0) & (rows < h) & (cols >= 0) & (cols < w)
            rows = np.clip(rows, 0, h - 1)
            cols = np.clip(cols, 0, w - 1)
            hits += blue[rows, cols] & valid
            n_off += 1
        blue_len = float((hits / n_off > 0.5).sum())
        # Each diagonal step covers sqrt(2) px, and the border annulus at the
        # corner is crossed radially — expected blue steps = depth / sqrt(2).
        expected = max(1.0, float(corner_depths[name]) / np.sqrt(2.0))
        values[name] = max(0.0, 1.0 - min(1.0, blue_len / expected))

    corners_worn = sum(1 for v in values.values() if v > thresholds.corner_worn_ratio)
    return values, corners_worn


def _corner_notch(
    blue: np.ndarray,
    starts: dict[str, int],
    canonical: int,
    thresholds: EstimatorThresholds,
) -> dict[str, float] | None:
    """Per-corner missing-blue blob THICKNESS (px) vs the other three corners.

    All four corners share the card's print geometry, so each corner window
    (mirror-aligned to look like a top-left) is compared against the erode-
    tolerant consensus of the other three: pixels the consensus says are blue
    but this corner lacks.  The metric is the distance-transform maximum of
    that missing region — a compact chip/lift notch is several px thick,
    while skew and die-cut variance leave only thin slivers.  Returns ``None``
    when the windows don't fit inside the crop (card too close to the edge).
    """
    h, w = blue.shape
    card_w = max(1, w - starts["left"] - starts["right"])
    radius = int(thresholds.corner_radius_frac * card_w)
    win_sz = radius + canonical + 8
    mask = blue.astype(np.uint8)
    top, bottom = starts["top"], starts["bottom"]
    left, right = starts["left"], starts["right"]

    windows = {
        "tl": mask[top : top + win_sz, left : left + win_sz],
        "tr": mask[top : top + win_sz, w - right - win_sz : w - right][:, ::-1],
        "bl": mask[h - bottom - win_sz : h - bottom, left : left + win_sz][::-1, :],
        "br": mask[h - bottom - win_sz : h - bottom, w - right - win_sz : w - right][::-1, ::-1],
    }
    if any(v.shape != (win_sz, win_sz) for v in windows.values()):
        return None

    stack = np.stack([windows[k] for k in ("tl", "tr", "bl", "br")]).astype(np.float32)
    kernel = np.ones((3, 3), np.uint8)
    thickness: dict[str, float] = {}
    for i, name in enumerate(("tl", "tr", "bl", "br")):
        consensus = cv2.erode((np.delete(stack, i, axis=0).sum(axis=0) >= 3).astype(np.uint8), kernel)
        missing = (consensus.astype(bool) & ~cv2.dilate(windows[name], kernel).astype(bool)).astype(np.uint8)
        if not missing.any():
            thickness[name] = 0.0
            continue
        dist = cv2.distanceTransform(missing, cv2.DIST_L2, 3)
        thickness[name] = float(dist.max())
    return thickness


def _border_scuff(
    lab: np.ndarray,
    views: dict[str, np.ndarray],
    starts: dict[str, int],
    inner_ends: dict[str, int],
    thresholds: EstimatorThresholds,
) -> tuple[float, dict[str, float]] | None:
    """Per-side border mottling: fraction of border-band blue pixels whose L
    sits ≥ scuff_l_delta above the band's own median.

    Abrasion thins the border ink to a lighter blue that still passes the
    b-channel gate, so it is invisible to every erosion-based metric; the
    bright-outlier fraction against the side's own median is immune to scan
    brightness and print-batch shifts. Columns are trimmed to the central
    70% so rounded-corner arcs and bed margins stay out of the band.
    """
    l_chan = lab[:, :, 0].astype(np.float32)
    l_views = {"top": l_chan, "bottom": l_chan[::-1], "left": l_chan.T, "right": l_chan[:, ::-1].T}
    fracs: dict[str, float] = {}
    for name, view in views.items():
        start, end = starts[name], inner_ends[name]
        length = view.shape[1]
        lo, hi = int(0.15 * length), int(0.85 * length)
        band = view[start:end, lo:hi]
        band_l = l_views[name][start:end, lo:hi]
        px = band_l[band]
        if px.size < 100:
            continue
        fracs[name] = float((px > np.median(px) + thresholds.scuff_l_delta).mean())
    if not fracs:
        return None
    vals = list(fracs.values())
    blend = 0.5 * max(vals) + 0.5 * (sum(vals) / len(vals))
    return blend, fracs


def _crease_score(profiles: dict[str, np.ndarray], thresholds: EstimatorThresholds) -> float | None:
    """Border-crossing crease heuristic on the per-position wear profiles.

    A crease is a NARROW run of near-total border erosion (wear above
    crease_cross_frac) whose neighborhood is otherwise quiet — broad edge wear
    erodes wide stretches and fails the quiet-neighbor test.  Returns the best
    qualifying run's mean wear, or ``None`` when clean.
    """
    best: float | None = None
    for wear in profiles.values():
        length = wear.size
        if length == 0:
            continue
        max_width = max(1, int(thresholds.crease_max_width_frac * length))
        deep = wear >= thresholds.crease_cross_frac
        idx = np.where(deep)[0]
        if idx.size == 0:
            continue
        # Split deep positions into consecutive runs.
        splits = np.where(np.diff(idx) > 1)[0] + 1
        for run in np.split(idx, splits):
            if run.size == 0 or run.size > max_width:
                continue
            lo, hi = int(run[0]), int(run[-1])
            # A run touching the trimmed profile boundary is corner-arc /
            # trim-edge residue, not a crease — require neighbors on BOTH sides.
            if lo == 0 or hi == length - 1:
                continue
            n0, n1 = max(0, lo - 3 * max_width), min(length, hi + 1 + 3 * max_width)
            neighborhood = np.concatenate([wear[n0:lo], wear[hi + 1 : n1]])
            if neighborhood.size == 0 or float(neighborhood.mean()) > thresholds.crease_neighbor_max:
                continue
            run_wear = float(wear[lo : hi + 1].mean())
            if best is None or run_wear > best:
                best = run_wear
    return best


def _sleeve_suspected(edge_ratios: dict[str, float], thresholds: EstimatorThresholds) -> bool:
    """Penny-sleeve guard (flags only, never changes condition): real wear is
    asymmetric, a plastic sleeve edge "whitens" (erodes blue on) most sides
    uniformly."""
    high_edges = sum(1 for r in edge_ratios.values() if r > thresholds.sleeve_uniform_ratio)
    return high_edges >= 3


def estimate_condition(
    back_image: Image.Image,
    thresholds: EstimatorThresholds = DEFAULT_THRESHOLDS,
    game: str = "pokemon",
) -> ConditionEstimate | None:
    """Estimate a card's condition from a BACK-of-card scan.

    Returns a :class:`ConditionEstimate` (suggest-only) or ``None`` when the
    scan cannot be trusted (no card-shaped crop with a substantially blue
    border ring — card fronts and bare scan beds fail here) or on any
    unexpected CV error.  Never raises.

    ``game`` gates the estimator entirely: every stage below reads the English
    Pokemon back, so nothing here generalizes.  A brown Magic back abstains on
    its own, but the *transformed face* of a double-faced card is another card
    front — a blue Magic frame clears the blue-run gate and graded a mint card
    DMG.
    """
    if game != "pokemon":
        return None
    try:
        selected = _select_card(back_image, thresholds)
        if selected is None:
            return None
        _lab, blue, views, starts, inner_ends, canonical, flags = selected

        edge_ratios, wear_profiles = _edge_wear(views, starts, inner_ends, canonical, thresholds)
        # Blend each side's mean with a deep percentile of its wear profile:
        # localized border damage (creases, dings) barely moves the mean but
        # dominates the profile tail.
        dw = thresholds.edge_deep_weight
        side_ratios = []
        side_maxes = []
        for name in edge_ratios:
            profile = wear_profiles[name]
            if profile.size:
                p_deep = float(np.percentile(profile, thresholds.edge_deep_percentile))
                side_maxes.append(float(np.percentile(profile, thresholds.deep_max_percentile)))
            else:
                p_deep = 0.0
                side_maxes.append(0.0)
            side_ratios.append((1.0 - dw) * edge_ratios[name] + dw * p_deep)
        edge_agg = 0.5 * max(side_ratios) + 0.5 * (sum(side_ratios) / len(side_ratios))
        deep_agg = sum(side_maxes) / len(side_maxes)

        corner_values, corners_worn = _corner_values(blue, starts, inner_ends, thresholds)
        corner_mean = sum(corner_values.values()) / len(corner_values)
        corner_agg = corner_mean + 0.02 * corners_worn

        # Corner chip/lift notches the diagonal probes miss (damage between
        # the 45-degree ray and the edge-profile trim). Flag-first signal:
        # the score bump is modest because die-cut variance overlaps the
        # bottom of the damage range.
        notch_values = _corner_notch(blue, starts, canonical, thresholds)
        notch_component = 0.0
        if notch_values:
            worst_notch = max(notch_values.values())
            if worst_notch >= thresholds.notch_flag_px:
                flags.append("corner_notch")
            if worst_notch >= thresholds.notch_score_px:
                notch_component = min(worst_notch / thresholds.notch_full_px, 1.0)

        sleeve_suspected = _sleeve_suspected(edge_ratios, thresholds)
        if sleeve_suspected:
            flags.append("sleeve_suspected")

        # Border scuff (mottled abrasion) — sleeve haze brightens the band the
        # same way, so suppress under sleeve suspicion like the crease check.
        scuff_component = 0.0
        scuff_values: dict[str, float] | None = None
        scuff_median = 0.0  # also feeds the learned back-wear model below
        if not sleeve_suspected:
            scuffed = _border_scuff(_lab, views, starts, inner_ends, thresholds)
            if scuffed is not None:
                scuff_blend, scuff_values = scuffed
                if scuff_blend >= thresholds.scuff_flag:
                    flags.append("border_scuff")
                # SCORE off the breadth-robust side MEDIAN, not the max-blend.
                # Real ink abrasion whitens a broad stretch of the border, so
                # several sides rise together and the median is elevated. A lone
                # bright side is the pokeball-swirl highlight bleeding into the
                # inner band on ONE edge — on Box1-28 clean backs (Grimer,
                # Krookodile, Sudowoodo) a single 0.055-0.06 side drove the
                # 0.5*max+0.5*mean blend to full and manufactured HP/MP grades,
                # while the box has no genuinely scuffed backs at all. The flag
                # still fires off the max blend so a suspicious side gets a human
                # eyeball; only the SCORE now demands the whitening be card-wide.
                sv = sorted(scuff_values.values())
                scuff_median = 0.5 * (sv[len(sv) // 2 - 1] + sv[len(sv) // 2]) if len(sv) >= 2 else 0.0
                span = thresholds.scuff_full - thresholds.scuff_floor
                scuff_component = min(max((scuff_median - thresholds.scuff_floor) / span, 0.0), 1.0)

        # Crease — glare streaks fake creases, so suppress under sleeve suspicion.
        crease_score = None if sleeve_suspected else _crease_score(wear_profiles, thresholds)
        crease_component = 0.0
        if crease_score is not None:
            flags.append("possible_crease")
            crease_component = min(crease_score, 1.0)

        # Interior line damage (creases/scratches that never touch the border)
        # via reference-back registration diff, graded by total merged mark
        # length. Replaces the old fixed floor-at-MP, which collapsed both a
        # single scanner-fiber artifact and a multi-crease DMG back to the
        # same MP grade. No-op when no template file exists.
        interior_component = 0.0
        if not sleeve_suspected:
            from app.services.back_diff import analyze_back

            diff = analyze_back(back_image)
            if (
                diff is not None
                and diff.n_lines >= thresholds.interior_min_lines
                and diff.line_len >= thresholds.interior_min_len
            ):
                flags.append("interior_lines")
                interior_component = min(diff.line_len, thresholds.interior_len_cap) / thresholds.interior_len_cap

        score = 100.0 * (
            thresholds.w_edge * edge_agg
            + thresholds.w_deep * deep_agg
            + thresholds.w_corner * corner_agg
            + thresholds.w_crease * crease_component
            + thresholds.w_interior * interior_component
            + thresholds.w_notch * notch_component
            + thresholds.w_scuff * scuff_component
        )

        condition = _condition_from_score(score, thresholds)

        # Learned back-wear rescue (suggest-only): the geometric ladder scores
        # ~0 on light broad border whitening (blue depth + corners intact), so a
        # played-but-undamaged back reads NM. The 2-feature logistic catches it.
        # It only FLOORS a clean read up to LP — crease/interior/deep still own
        # MP/HP, and it never demotes. Suppressed under sleeve suspicion (haze
        # inflates the same border-brightness scatter it keys on). No-op when the
        # model file is absent, so behaviour degrades to the geometric ladder.
        border_lstd = _border_lstd(_lab, views, starts, inner_ends) if not sleeve_suspected else 0.0
        back_wear_prob = _back_wear_prob(border_lstd, scuff_median) if not sleeve_suspected else None
        model = _load_back_wear_model()
        if back_wear_prob is not None and model is not None and back_wear_prob >= model["threshold"]:
            flags.append("back_wear")
            if condition == "NM":
                condition = "LP"
                score = max(score, thresholds.cutoff_lp)

        metrics = ConditionMetrics(
            edge_whitening={k: round(float(v), 4) for k, v in edge_ratios.items()},
            corner_whitening={k: round(float(v), 4) for k, v in corner_values.items()},
            corners_worn=int(corners_worn),
            crease_score=round(float(crease_score), 4) if crease_score is not None else None,
            corner_notch={k: round(float(v), 2) for k, v in notch_values.items()} if notch_values else None,
            border_scuff={k: round(float(v), 4) for k, v in scuff_values.items()} if scuff_values else None,
            border_lstd=round(float(border_lstd), 3) if border_lstd else None,
            back_wear_prob=round(float(back_wear_prob), 3) if back_wear_prob is not None else None,
        )
        return ConditionEstimate(
            condition=condition,
            score=round(float(score), 4),
            metrics=metrics,
            flags=flags,
            version=5,
        )
    except Exception:
        # Suggest-only: never raise into callers.
        logger.warning("condition estimation failed", exc_info=True)
        return None
