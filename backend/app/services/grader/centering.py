"""Centering measurement on a rectified card image.

``measure_centering`` finds, per side, the card cut (outer line) and the inner
edge of the printed border (inner line), and ``centering_from_lines`` turns any
pair of boxes — auto-detected or user-adjusted — into PSA-style ratios.

The inner edge is found per scanline against a colour model of the border
itself (LAB median + MAD sampled just inside the cut), walking inward until the
colour leaves the model. That is border-colour agnostic: yellow (vintage/SWSH),
silver (SV), white, and the blue card back all work the same way. Full-art /
borderless cards have no consistent transition and come back with low
confidence and a symmetric guess for the user to correct.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from app.models.grader import Box, Centering, Lines

SIDES = ("top", "right", "bottom", "left")

_N_SCANLINES = 40
_SCAN_SPAN = (0.15, 0.85)  # middle 70% of each side
_SKIP_FRAC = 0.015  # of card width: past edge whitening before modelling the border
_MODEL_FRAC = 0.012  # of card width: depth of the border colour sample
_MAX_DEPTH_FRAC = 0.15  # of the perpendicular dimension
_MIN_DIST = 12.0  # LAB distance floor for "left the border colour"
_MAD_K = 4.0
_RUN = 3  # consecutive off-model px that make a transition
_MIN_FOUND_FRAC = 0.5  # below this a side falls back to the symmetric guess
_FALLBACK_DEPTH_FRAC = 0.03  # of card width, when nothing is found anywhere
_FALLBACK_CONF = 0.25
_OUTER_MIN_GRAD = 10.0
_CORNER_RADIUS_MM = 3.0
_BLUE_B_MAX = 120.0  # OpenCV LAB b below this is the card-back blue
_BLUE_BACK_MIN_FRAC = 0.6


def _views(arr: np.ndarray) -> dict[str, np.ndarray]:
    """Per-side views with axis 0 = depth from that edge inward, axis 1 = along it."""
    return {
        "top": arr,
        "right": np.swapaxes(arr[:, ::-1], 0, 1),
        "bottom": arr[::-1],
        "left": np.swapaxes(arr, 0, 1),
    }


@dataclass(frozen=True)
class _SideScan:
    outer: float  # px of background before the cut
    depth: float  # aggregated border depth (px), nan when not found
    found_frac: float
    confidence: float
    slope: float  # d(depth)/d(along), from the per-scanline transitions


def _background(lab: np.ndarray) -> np.ndarray:
    """Background colour from the image's corner tips, outside the rounded card corners.

    A square of 0.25 r at each corner lies wholly outside a radius-r arc."""
    h, w = lab.shape[:2]
    s = max(2, round(0.25 * _CORNER_RADIUS_MM * w / 63.0))
    tips = [lab[:s, :s], lab[:s, w - s :], lab[h - s :, :s], lab[h - s :, w - s :]]
    return np.median(np.concatenate([t.reshape(-1, 3) for t in tips]), axis=0)


def _outer_offset(view: np.ndarray, window: int, bg: np.ndarray) -> int:
    """Background rows left before the cut (rectify usually leaves 0-2).

    Only a step whose outside looks like the background counts: a whitened
    edge is also a bright step at the cut, but it's card, not margin."""
    length = view.shape[1]
    prof = view[: window + 1, int(0.1 * length) : int(0.9 * length)].mean(axis=1)
    card = prof[-1]
    contrast = float(np.linalg.norm(card - bg))
    if contrast < _OUTER_MIN_GRAD:
        return 0
    grad = np.linalg.norm(np.diff(prof, axis=0), axis=1)
    k = int(grad.argmax())
    outside_is_bg = float(np.linalg.norm(prof[0] - bg)) < 0.5 * contrast
    return k + 1 if grad[k] >= _OUTER_MIN_GRAD and outside_is_bg else 0


def _scan_side(view: np.ndarray, outer: int, card_w: int) -> _SideScan:
    """Walk ~40 scanlines inward from the cut; see the module docstring."""
    depth_cap = int(_MAX_DEPTH_FRAC * view.shape[0])
    skip = max(1, round(_SKIP_FRAC * card_w))
    model_len = max(3, round(_MODEL_FRAC * card_w))
    length = view.shape[1]
    positions = np.linspace(_SCAN_SPAN[0] * length, _SCAN_SPAN[1] * length, _N_SCANLINES).astype(int)
    found_pos: list[float] = []
    found_depth: list[float] = []
    for pos in positions:
        lo, hi = max(0, pos - 1), min(length, pos + 2)
        prof = view[outer : outer + depth_cap, lo:hi].mean(axis=1)
        model = prof[skip : skip + model_len]
        if len(model) < model_len:
            continue
        med = np.median(model, axis=0)
        mad = np.median(np.abs(model - med), axis=0)
        thresh = max(_MIN_DIST, _MAD_K * float(np.linalg.norm(mad)))
        dist = np.linalg.norm(prof - med, axis=1)
        off = dist > thresh
        runs = np.convolve(off[skip:].astype(np.int32), np.ones(_RUN, dtype=np.int32), "valid") == _RUN
        hits = np.flatnonzero(runs)
        if hits.size == 0:
            continue
        r = skip + int(hits[0])
        # Sub-pixel: where the distance crosses half the step height, measured
        # between pixel centres (pixel i spans [i, i+1) from the cut).
        half = 0.5 * float(np.median(dist[r : r + _RUN]))
        j = r
        while j - 1 > skip and dist[j - 1] >= half:
            j -= 1
        d0, d1 = float(dist[j - 1]), float(dist[j])
        frac = (half - d0) / (d1 - d0) if d1 > d0 else 0.5
        found_pos.append(float(pos))
        found_depth.append(j - 0.5 + float(np.clip(frac, 0.0, 1.0)))

    found_frac = len(found_depth) / _N_SCANLINES
    if len(found_depth) < 3:
        return _SideScan(float(outer), float("nan"), found_frac, 0.0, 0.0)
    depths = np.array(found_depth)
    med = float(np.median(depths))
    q1, q3 = np.percentile(depths, [25, 75])
    spread_conf = float(np.clip(1.0 - (q3 - q1) / max(0.3 * med, 3.0), 0.0, 1.0))
    # Robust slope: fit only scanlines near the median (text, holo sparkle and
    # nicks produce early/late outliers).
    keep = np.abs(depths - med) <= max(2.0, 3.0 * float(np.median(np.abs(depths - med))))
    slope = float(np.polyfit(np.array(found_pos)[keep], depths[keep], 1)[0]) if keep.sum() >= 3 else 0.0
    return _SideScan(float(outer), med, found_frac, found_frac * spread_conf, slope)


def is_blue_back(card_bgr: np.ndarray) -> bool:
    """True when the border ring is the solid blue of a Pokemon card back."""
    lab = cv2.cvtColor(card_bgr, cv2.COLOR_BGR2LAB)
    w = card_bgr.shape[1]
    lo, hi = round(0.015 * w), max(round(0.04 * w), round(0.015 * w) + 1)
    fracs = []
    for view in _views(lab[:, :, 2]).values():
        length = view.shape[1]
        band = view[lo:hi, int(0.15 * length) : int(0.85 * length)]
        fracs.append(float((band < _BLUE_B_MAX).mean()))
    return float(np.mean(fracs)) >= _BLUE_BACK_MIN_FRAC


def _blue_border_depths(card_bgr: np.ndarray) -> dict[str, float] | None:
    """Per-side blue border depth from the back condition estimator's locator."""
    from app.services.condition_estimation import (
        DEFAULT_THRESHOLDS,
        _adaptive_blue_mask,
        _locate_border,
        _oriented_views,
    )

    lab = cv2.cvtColor(card_bgr, cv2.COLOR_BGR2LAB)
    blue = _adaptive_blue_mask(lab, DEFAULT_THRESHOLDS)
    located = _locate_border(_oriented_views(blue), blue.shape[0], blue.shape[1], DEFAULT_THRESHOLDS)
    if located is None:
        return None
    starts, inner_ends, _canonical = located
    return {side: float(inner_ends[side] - starts[side]) for side in SIDES}


def centering_from_lines(lines: Lines, *, confidence: float = 1.0, skew_deg: float = 0.0) -> Centering:
    """PSA-style centering ratios from outer/inner boxes (pure; used for user edits)."""
    o, i = lines.outer, lines.inner

    def pair(near: float, far: float) -> tuple[float, float]:
        near, far = max(near, 0.0), max(far, 0.0)
        if near + far <= 0:
            return 50.0, 50.0
        first = round(100.0 * near / (near + far), 2)
        return first, round(100.0 - first, 2)

    lr = pair(i.left - o.left, o.right - i.right)
    tb = pair(i.top - o.top, o.bottom - i.bottom)
    return Centering(
        lr=lr,
        tb=tb,
        worst=max(*lr, *tb),
        confidence=round(float(np.clip(confidence, 0.0, 1.0)), 3),
        skew_deg=round(skew_deg, 2),
    )


def measure_centering(card_bgr: np.ndarray, *, blue_back: bool = False) -> tuple[Lines, float, float]:
    """Auto-detect centering lines on a rectified card.

    Returns ``(lines, confidence, skew_deg)``. ``blue_back`` cross-checks the
    depths against the back condition estimator's blue-border locator and
    lowers confidence when they disagree.
    """
    h, w = card_bgr.shape[:2]
    lab = cv2.cvtColor(card_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    views = _views(lab)
    outer_window = max(4, round(0.004 * w))
    bg = _background(lab)
    scans = {side: _scan_side(v, _outer_offset(v, outer_window, bg), w) for side, v in views.items()}

    good = [s.depth for s in scans.values() if s.found_frac >= _MIN_FOUND_FRAC and not np.isnan(s.depth)]
    fallback_depth = float(np.median(good)) if good else _FALLBACK_DEPTH_FRAC * w
    depths: dict[str, float] = {}
    fell_back = False
    for side, s in scans.items():
        if s.found_frac >= _MIN_FOUND_FRAC and not np.isnan(s.depth):
            depths[side] = s.depth
        else:
            depths[side] = fallback_depth
            fell_back = True

    side_conf = [s.confidence for s in scans.values()]
    confidence = 0.5 * min(side_conf) + 0.5 * float(np.mean(side_conf))
    if fell_back:
        confidence = min(confidence, _FALLBACK_CONF)
    if blue_back:
        blue = _blue_border_depths(card_bgr)
        tol = max(3.0, 0.2 * w / 63.0)
        if blue is None or any(abs(blue[side] - depths[side]) > tol for side in SIDES):
            confidence *= 0.6

    # Frame rotation vs the (axis-aligned) cut, from each pair of opposite sides.
    rot_v = float(np.degrees(np.arctan(0.5 * (-scans["left"].slope + scans["right"].slope))))
    rot_h = float(np.degrees(np.arctan(0.5 * (scans["top"].slope - scans["bottom"].slope))))
    skew = rot_v if abs(rot_v) >= abs(rot_h) else rot_h

    o = {side: scans[side].outer for side in SIDES}
    outer = Box(left=o["left"], top=o["top"], right=w - o["right"], bottom=h - o["bottom"])
    inner = Box(
        left=outer.left + depths["left"],
        top=outer.top + depths["top"],
        right=outer.right - depths["right"],
        bottom=outer.bottom - depths["bottom"],
    )
    return Lines(outer=outer, inner=inner), float(np.clip(confidence, 0.0, 1.0)), skew
