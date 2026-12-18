"""Corner / edge whitening and surface reads on a rectified card.

``analyze_wear`` scores the four corners and four edges of one side (0 = nothing
detected, 1 = severe) and reads the surface where that's possible:

* Blue Pokemon back: drives the back condition estimator's internals
  (``condition_estimation``) on the rectified image — blue-border erosion
  profiles per side, diagonal corner probes, corner-notch thickness and border
  scuff — and the reference-diff line detector (``back_diff``) for the surface.
* Fronts (and non-blue backs): a per-side border colour model (LAB median + MAD,
  from between the centering lines) against a thin strip at the cut. Whitening
  is paper showing through: much brighter, or much less chromatic, than the
  border, never more colourful, and local — it must stand out from the edge's
  own rim profile (a line running the whole edge is the cut face or a slab
  well) and from the border just behind it (haze and art are bright at every
  depth). The cut is registered per position first, so a crop sitting a few
  px off the card doesn't expose background as "whitening". Fat bright blobs
  are glare. Corners also compare the card silhouette against an ideal 3 mm
  rounded corner (missing/extra area) when background and border separate.
* Crops whose corners don't show the rounded cut against background (rectify
  landed inside the card) and photos under ``MIN_WEAR_PX_PER_MM`` are not
  read at all: zero-confidence locations, so the grade falls back to its prior.

* On top of that, every side at >= ``SPECK_MIN_PX_PER_MM`` gets a contour
  speck read (``_contour_specks``): a small white chip on the cut that stands
  out of the rim along the contour, which the area-based strip read misses.

Audit (2026-09-25, 36 eBay PSA 9 slab listings): locations scoring > 0.5 fell
from 40-83% to 2-14%; what remains is mostly specks at the cut on back edges.
Speck read audit (2026-09-25, 451 saved analyses): the only new > 0.5 locations
are white chips on PSA cert-scan back corners/edges; eBay photos are unchanged.

Scores are resolution-honest: each location carries a confidence from px/mm
(and slab / silver-border penalties), and grade.py shrinks low-confidence
passes toward a prior instead of reading "nothing seen" as "clean".
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np

from app.models.grader import Box, CornerName, EdgeName, Lines, Rect, Side, Surface, WearLocation
from app.services.grader.centering import is_blue_back
from app.services.grader.grade import location_pass_prob, surface_pass_prob

CORNERS: tuple[CornerName, ...] = ("tl", "tr", "br", "bl")
EDGES: tuple[EdgeName, ...] = ("top", "right", "bottom", "left")

CORNER_RADIUS_MM = 3.0  # Pokemon card die-cut corner radius
STRIP_MM = 0.6  # whitening strip depth from the cut
CORNER_BAND_MM = 0.9  # whitening band depth along the corner arc
GLARE_MIN_MM = 1.5  # bright blobs at least this thick are glare
GLARE_BLUR_MM = 3.0  # local-mean scale for the specular test
SPECULAR_V = 240.0  # specular test (finish_estimation): V > 240 and 12 above local mean
SPECULAR_MARGIN = 12.0
L_DELTA_MIN, L_MAD_K = 18.0, 3.0  # whitening: L above the border model by this much
C_DELTA_MIN, C_MAD_K = 15.0, 3.0  # ...or chroma below it by this much (coloured borders)
SILVER_CHROMA = 14.0  # border chroma below this reads as silver/white/grey: L-only test
BG_MIN_DIST = 20.0  # background must differ this much from the border to judge the silhouette
BG_MATCH_DIST = 25.0
SILHOUETTE_MIN_SEP = 40.0  # background-border LAB gap needed to trust missing/extra corner material
SILHOUETTE_TOL_MM = 0.25  # cut tolerance: tips beyond 2x this outside the arc sample the background
# Missing/extra corner material must be this deep: perspective through slab
# plastic and the photo's own blur put a clean arc ~0.3 mm off the ideal one.
SILHOUETTE_DEPTH_MM = 0.5
# Score = 1 - exp(-defect_area / scale): ~0.3 mm² (a 0.5 x 0.6 mm nick) reads ~0.63.
EDGE_AREA_SCALE_MM2 = 0.3
CORNER_AREA_SCALE_MM2 = 0.3
MIN_DEFECT_MM = 0.15  # components smaller than this square are noise
MIN_DEFECT_PX = 6  # ...or than this many px: a 2x2 speck at the rim is JPEG/sensor noise
MAX_BOXES = 8
REG_SEARCH_MM = 1.0  # how far behind the ideal outer line the real cut may sit (rectify / slab crop error)
BASELINE_MM = 12.0  # along-edge window of an edge's own rim profile; whitening is local, geometry isn't
TIP_MAD_MAX = 12.0  # background outside a real corner arc is near-uniform (L MAD); art isn't
MIN_VISIBLE_CORNERS = 3  # corners that must show background outside the arc for the cut to count as in view
PAPER_CHROMA_SLACK = 5.0  # whitening is at most this much more chromatic than its border
DEEP_MM = 0.8  # border behind the corner band that an edge's rim pixels are contrasted against
BLEND_TOL = 12.0  # LAB distance from the background-border mixing line that still reads as an anti-aliased cut
UNCERTAIN_BORDER_CONF = 0.3  # centering confidence below which the border model is suspect
MIN_WEAR_PX_PER_MM = 6.0  # below this the 0.6 mm whitening strip is ~3 px: there is nothing to read
# Contour specks (``_contour_specks``): a chip of paper at the cut, told from the
# cut's own rim by standing out from its neighbours along the contour.
SPECK_OUT_MM = 0.5  # how far outside the ideal outline the real cut may sit (tighter real corner radius)
SPECK_SMOOTH_MM = 1.0  # along-contour median of the registered cut: a chip must not move the cut
SPECK_WINDOW_MM = 3.0  # along-contour baseline reach either side of a pixel...
SPECK_GAP_MM = 0.5  # ...skipping this much next to it: runs up to ~2 x (gap + half the flank) stand out
# Whiteness = LAB distance to paper white (SPECK_PAPER_L, neutral); "excess" is
# how much closer to white a pixel is than the rim along the contour.
SPECK_WEAK_DL = 25.0  # excess for a pixel to join a speck
SPECK_STRONG_DL = 60.0  # ...and a speck's whitest pixel must have this much
SPECK_PAPER_L, SPECK_PAPER_FRAC = 235.0, 0.5  # ...and be at least halfway from the border to paper white
SPECK_FULL_DL = 100.0  # excess that counts a pixel as fully white paper
SPECK_MIN_PX = 6  # smaller components are JPEG ringing
SPECK_FRINGE_MM = 0.1  # a chip's own blur spills this far past the cut
SPECK_BORDER_DIST = 40.0  # LAB distance from the border model that still reads as border (texture, shading)
# Below this a 0.2 mm chip is ~3 px: indistinguishable from JPEG ringing, foil
# sparkle and slab glints (eBay slab photos run ~10 px/mm, PSA cert scans 17-30).
SPECK_MIN_PX_PER_MM = 15.0
SPECK_SCALE_MM2 = 0.01  # score = 1 - exp(-white_area / scale): a 0.1 x 0.1 mm white chip reads ~0.63

LOW_CONF_NOTE = "Not reliably visible at this resolution — nothing detected here is not proof it's clean"
UNREAD_CUT_NOTE = "The card's cut edge wasn't located in this photo — corners/edges not read"
UNREAD_RES_NOTE = "Photo too small to read corners/edges"
FRONT_SURFACE_NOTE = (
    "Front surface (scratches, print lines, dents) can't be judged reliably from photos — inspect the zooms"
)


def location_confidence(px_per_mm: float, slabbed: bool, silver: bool = False) -> float:
    """How much a clean read at this resolution is worth (0.15..1)."""
    conf = min(max((px_per_mm - 8.0) / 12.0, 0.15), 1.0)
    return conf * (0.6 if slabbed else 1.0) * (0.5 if silver else 1.0)


def _location(
    name: CornerName | EdgeName, score: float, confidence: float, boxes: list[Rect], note: str | None = None
) -> WearLocation:
    kind = "corner" if name in CORNERS else "edge"
    if note is None and confidence < 0.5:
        note = LOW_CONF_NOTE
    return WearLocation(
        location=name,
        score=round(float(score), 4),
        pass_prob=round(location_pass_prob(kind, score, confidence), 4),
        confidence=round(confidence, 3),
        defect_boxes=boxes[:MAX_BOXES],
        note=note,
    )


# ---------------------------------------------------------------------------
# Fronts: border colour model vs a strip at the cut
# ---------------------------------------------------------------------------


def _rounded_rect_inside_dist(xs: np.ndarray, ys: np.ndarray, outer: Box, radius: float) -> np.ndarray:
    """Signed distance (px) of pixel centres inside an ideal rounded-rect card (negative outside)."""
    cx, cy = 0.5 * (outer.left + outer.right), 0.5 * (outer.top + outer.bottom)
    hx, hy = 0.5 * (outer.right - outer.left) - radius, 0.5 * (outer.bottom - outer.top) - radius
    qx = np.abs(xs + 0.5 - cx) - hx
    qy = np.abs(ys + 0.5 - cy) - hy
    outside = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0))
    inside = np.minimum(np.maximum(qx, qy), 0)
    return -(outside + inside - radius)


def _glare_mask(bgr: np.ndarray, px_per_mm: float) -> np.ndarray:
    """Specular pixels in blobs at least GLARE_MIN_MM thick (dilated a touch)."""
    v = bgr.max(axis=2).astype(np.float32)
    local = cv2.GaussianBlur(v, (0, 0), max(1.0, GLARE_BLUR_MM * px_per_mm))
    spec = ((v > SPECULAR_V) & (v > local + SPECULAR_MARGIN)).astype(np.uint8)
    if not spec.any():
        return spec.astype(bool)
    _n, labels = cv2.connectedComponents(spec, connectivity=8)
    dist = cv2.distanceTransform(spec, cv2.DIST_L2, 3)
    fat = np.unique(labels[dist >= 0.5 * GLARE_MIN_MM * px_per_mm])
    fat = fat[fat > 0]
    if fat.size == 0:
        return np.zeros(spec.shape, dtype=bool)
    glare = np.isin(labels, fat).astype(np.uint8)
    k = max(3, round(0.3 * px_per_mm) | 1)
    return cv2.dilate(glare, np.ones((k, k), np.uint8)).astype(bool)


def _side_models(
    lab: np.ndarray, lines: Lines, strip: int
) -> tuple[dict[EdgeName, dict[str, np.ndarray | float]], dict[EdgeName, tuple[slice, slice]]]:
    """Per-side border colour model from the band between the centering lines, and that band's slices."""
    o, i = lines.outer, lines.inner
    h, w = lab.shape[:2]
    # (border start, border end, vertical side?, cut at the end?)
    spans: dict[EdgeName, tuple[float, float, bool, bool]] = {
        "top": (o.top, i.top, False, False),
        "bottom": (i.bottom, o.bottom, False, True),
        "left": (o.left, i.left, True, False),
        "right": (i.right, o.right, True, True),
    }
    chroma = np.hypot(lab[:, :, 1] - 128.0, lab[:, :, 2] - 128.0)
    models: dict[EdgeName, dict[str, np.ndarray | float]] = {}
    bands: dict[EdgeName, tuple[slice, slice]] = {}
    for side, (start, end, vertical, cut_at_end) in spans.items():
        lo, hi = int(start), int(end)
        # Skip the whitening strip at the cut and the anti-aliased inner edge.
        d0, d1 = (lo + 1, hi - 2 * strip) if cut_at_end else (lo + 2 * strip, hi - 1)
        if d1 - d0 < 2:  # border too thin for the skip: sample all of it
            d0, d1 = lo, max(hi, lo + 1)
        along = h if vertical else w
        a0, a1 = int(0.15 * along), int(0.85 * along)
        sl = (slice(a0, a1), slice(d0, d1)) if vertical else (slice(d0, d1), slice(a0, a1))
        bands[side] = sl
        px = lab[sl].reshape(-1, 3)
        c = chroma[sl].ravel()
        med = np.median(px, axis=0)
        med_c = float(np.median(c))
        models[side] = {
            "lab": med,
            "L": float(med[0]),
            "mad_L": float(np.median(np.abs(px[:, 0] - med[0]))),
            "C": med_c,
            "mad_C": float(np.median(np.abs(c - med_c))),
        }
    return models, bands


def _whitened(
    lab: np.ndarray, chroma: np.ndarray, model: dict[str, np.ndarray | float], silver: bool, *, paper_only: bool = True
) -> np.ndarray:
    """Paper showing through: brighter (or washed out) vs the border, and (``paper_only``) never more colourful."""
    lightness = lab[:, :, 0]
    neutral = chroma <= float(model["C"]) + PAPER_CHROMA_SLACK if paper_only else np.ones(chroma.shape, dtype=bool)
    bright_min = float(model["L"]) + max(L_DELTA_MIN, L_MAD_K * float(model["mad_L"]))
    bright = lightness > bright_min
    if silver:
        return bright & neutral
    chroma_max = float(model["C"]) - max(C_DELTA_MIN, C_MAD_K * float(model["mad_C"]))
    washed = (chroma < chroma_max) & (lightness > float(model["L"]) - 10.0)
    return (bright | washed) & neutral


def _merge_models(a: dict[str, np.ndarray | float], b: dict[str, np.ndarray | float]) -> dict[str, np.ndarray | float]:
    return {k: (np.asarray(a[k]) + np.asarray(b[k])) / 2.0 for k in a}


def _defects(mask: np.ndarray, px_per_mm: float, x0: int, y0: int) -> tuple[float, list[Rect]]:
    """Opened defect mask -> (area in mm², boxes in image px) for components above the noise floor."""
    kernel = np.ones((3, 3) if px_per_mm >= 12 else (2, 2), np.uint8)
    opened = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, kernel)
    n, _labels, stats, _ = cv2.connectedComponentsWithStats(opened, connectivity=8)
    min_area = max(MIN_DEFECT_PX, (MIN_DEFECT_MM * px_per_mm) ** 2)
    area = 0.0
    boxes: list[tuple[int, Rect]] = []
    pad = 2
    for k in range(1, n):
        x, y, bw, bh, a = (int(v) for v in stats[k])
        if a < min_area:
            continue
        area += a
        boxes.append((a, Rect(x=x0 + x - pad, y=y0 + y - pad, w=bw + 2 * pad, h=bh + 2 * pad)))
    boxes.sort(key=lambda t: -t[0])
    return area / (px_per_mm**2), [b for _, b in boxes]


def _view(a: np.ndarray, side: EdgeName) -> np.ndarray:
    """Edge-canonical view (no copy): rows run from the cut inward, columns along the edge in image order."""
    if side == "top":
        return a
    if side == "bottom":
        return a[::-1]
    if side == "left":
        return np.swapaxes(a, 0, 1)
    return np.swapaxes(a[:, ::-1], 0, 1)


def _rolling_median(x: np.ndarray, win: int, mode: Literal["edge", "wrap"] = "edge") -> np.ndarray:
    """Median over a centred window along the last axis (padded by ``mode``; long windows are strided to ~48 samples)."""
    win = max(1, min(win, x.shape[-1]) | 1)
    half = win // 2
    padded = np.pad(x, [(0, 0)] * (x.ndim - 1) + [(half, half)], mode=mode)
    windows = np.lib.stride_tricks.sliding_window_view(padded, win, axis=-1)
    return np.median(windows[..., :: max(1, win // 48)], axis=-1)


def _on_mix_line(px: np.ndarray, bg: np.ndarray, border: np.ndarray) -> np.ndarray:
    """Pixels explainable as an anti-aliased blend of background and border (not paper)."""
    d = border - bg
    t = np.clip(((px - bg) @ d) / max(float(d @ d), 1e-6), 0.0, 1.0)
    return np.linalg.norm(px - (bg + t[..., None] * d), axis=-1) < BLEND_TOL


@dataclass
class _Rim:
    """One edge's rim, sampled from the locally registered cut inward.

    ``cut`` is the per-position depth (px) of the real cut behind the ideal
    outer line; ``base_*`` are per-depth medians along the edge — the edge's
    own rim profile, which a uniform reflection off the cut face or a slab
    well lives in and real (local) whitening stands out from.
    """

    cut: np.ndarray
    base_L: np.ndarray
    base_C: np.ndarray
    mad_L: np.ndarray
    mad_C: np.ndarray

    def cut_near(self, end: Literal["lo", "hi"]) -> float:
        n = max(3, self.cut.size // 7)
        return float(np.median(self.cut[:n] if end == "lo" else self.cut[-n:])) if self.cut.size else 0.0


def _relative_white(
    L: np.ndarray,
    C: np.ndarray,
    base_L: np.ndarray,
    base_C: np.ndarray,
    mad_L: np.ndarray,
    mad_C: np.ndarray,
    silver: bool,
) -> np.ndarray:
    """Brighter (or, on coloured borders, less chromatic) than the edge's own rim at that depth."""
    bright = L - base_L > np.maximum(L_DELTA_MIN, L_MAD_K * mad_L)
    if silver:
        return bright
    return bright | (base_C - C > np.maximum(C_DELTA_MIN, C_MAD_K * mad_C))


def _cut_in_view(
    tips: list[np.ndarray],
    bg: np.ndarray | None,
    models: dict[EdgeName, dict[str, np.ndarray | float]],
    corner_sides: dict[CornerName, tuple[EdgeName, EdgeName]],
) -> bool:
    """Whether the crop's corners really are the card's rounded cut against background.

    A crop that landed inside the card (a slab well, a full-art frame) has
    border or artwork beyond the ideal arcs: tips that match the border, vary
    like art, or disagree between corners. Reading "whitening" there reads art.
    """
    if bg is None:
        return False
    visible = 0
    for px, (a, b) in zip(tips, corner_sides.values(), strict=True):
        if len(px) < 20:
            continue
        med = np.median(px, axis=0)
        border = 0.5 * (np.asarray(models[a]["lab"]) + np.asarray(models[b]["lab"]))
        uniform = float(np.median(np.abs(px[:, 0] - med[0]))) <= TIP_MAD_MAX
        agrees = float(np.linalg.norm(med - bg)) < BG_MATCH_DIST
        distinct = float(np.linalg.norm(med - border)) > BG_MIN_DIST
        visible += uniform and agrees and distinct
    return visible >= MIN_VISIBLE_CORNERS


PERIMETER: tuple[CornerName | EdgeName, ...] = ("top", "tr", "right", "br", "bottom", "bl", "left", "tl")


def _perimeter(outer: Box, radius: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The ideal rounded-rect outline, ~1 px apart, clockwise from the top edge.

    Returns x, y (continuous coords, pixel i spans [i, i+1]), the inward unit
    normal (nx, ny) and each point's index into ``PERIMETER``."""
    left, top, right, bottom, r = outer.left, outer.top, outer.right, outer.bottom, radius

    def line(x0: float, y0: float, x1: float, y1: float, nx: float, ny: float) -> tuple[np.ndarray, ...]:
        u = (np.arange(n := max(2, round(math.hypot(x1 - x0, y1 - y0)))) + 0.5) / n
        return x0 + (x1 - x0) * u, y0 + (y1 - y0) * u, np.full(n, nx), np.full(n, ny)

    def arc(cx: float, cy: float, start_deg: float) -> tuple[np.ndarray, ...]:
        a = math.radians(start_deg) + 0.5 * math.pi * (np.arange(n := max(2, round(0.5 * math.pi * r))) + 0.5) / n
        return cx + r * np.cos(a), cy + r * np.sin(a), -np.cos(a), -np.sin(a)

    parts = [
        line(left + r, top, right - r, top, 0.0, 1.0),
        arc(right - r, top + r, -90.0),
        line(right, top + r, right, bottom - r, -1.0, 0.0),
        arc(right - r, bottom - r, 0.0),
        line(right - r, bottom, left + r, bottom, 0.0, -1.0),
        arc(left + r, bottom - r, 90.0),
        line(left, bottom - r, left, top + r, 1.0, 0.0),
        arc(left + r, top + r, 180.0),
    ]
    xs, ys, nxs, nys = (np.concatenate([p[k] for p in parts]) for k in range(4))
    seg = np.concatenate([np.full(p[0].size, i) for i, p in enumerate(parts)])
    return xs, ys, nxs, nys, seg


def _contour_specks(
    lab: np.ndarray,
    glare: np.ndarray,
    outer: Box,
    radius: float,
    px_per_mm: float,
    bg: np.ndarray,
    models: dict[EdgeName, dict[str, np.ndarray | float]],
) -> dict[CornerName | EdgeName, tuple[float, list[Rect]]]:
    """Paper chips at the card's cut: (score, boxes) per location that has any.

    The rim is unwrapped along the whole outline (corner arcs included) into
    depth x contour position, with the real cut registered per position
    against the background. A chip is a short run of rim much whiter (closer
    to paper white in LAB) than the rim at the same depth a few mm either way
    along the contour. That is what separates wear from geometry: the cut face
    or a slab well lights the whole edge evenly and sits in the baseline. It
    must also be paper where border should be (border either side of it, not
    outside where the border starts, nothing bright continuing it outward —
    slab-well reflections touch the cut from outside) and outshine any speck
    in the border behind it (foil sparkle, print texture). Scores come from
    the white-equivalent area, so even a ~0.1 mm fleck of full-white paper counts.
    """
    names = PERIMETER
    xs, ys, nxs, nys, seg = _perimeter(outer, radius)
    border_by_seg = []
    for name in names:
        if name in EDGES:
            border_by_seg.append(models[name])
        else:
            a, b = {"tl": ("top", "left"), "tr": ("top", "right"), "br": ("bottom", "right"), "bl": ("bottom", "left")}[
                name
            ]
            border_by_seg.append(_merge_models(models[a], models[b]))
    border_lab = np.stack([np.asarray(m["lab"], np.float32) for m in border_by_seg])[seg]
    border_L = np.array([float(m["L"]) for m in border_by_seg])[seg]
    border_C = np.array([float(m["C"]) for m in border_by_seg])[seg]

    out = max(2, round(SPECK_OUT_MM * px_per_mm))
    search = max(2, round(REG_SEARCH_MM * px_per_mm))
    strip = max(2, round(STRIP_MM * px_per_mm))
    deep = max(2, round(DEEP_MM * px_per_mm))
    t = np.arange(-out, search + strip + 3 + deep, dtype=np.float32)
    map_x = (xs[None, :] + t[:, None] * nxs[None, :] - 0.5).astype(np.float32)
    map_y = (ys[None, :] + t[:, None] * nys[None, :] - 0.5).astype(np.float32)
    # Past the image edge is background: tight crops put the cut right on it.
    fill = tuple(float(v) for v in bg)
    s_lab = cv2.remap(lab, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=fill)
    s_glare = cv2.remap(glare.astype(np.uint8), map_x, map_y, cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT)

    # Register the cut: first non-background sample from outside, smoothed along the contour.
    d_bg = np.linalg.norm(s_lab - bg, axis=2)
    d_border = np.linalg.norm(s_lab - border_lab[None], axis=2)
    bg_like = (d_bg < d_border) & (d_bg < BG_MATCH_DIST)
    border_like = (d_border < d_bg) & (d_border < SPECK_BORDER_DIST)
    head = bg_like[: out + search]
    first = np.where(head.all(axis=0), head.shape[0], np.argmin(head, axis=0)).astype(np.float32)
    cut = np.round(_rolling_median(first, max(3, round(SPECK_SMOOTH_MM * px_per_mm)), "wrap")).astype(int)
    fringe = max(2, round(SPECK_FRINGE_MM * px_per_mm))
    outside_bright = ~bg_like & ~border_like & (s_lab[:, :, 0] > np.maximum(bg[0], border_L) + L_DELTA_MIN)
    # Where the printed border starts, per position (a chip must not sit outside it).
    head = border_like[: out + search]
    border_start = np.where(head.any(axis=0), np.argmax(head, axis=0), head.shape[0]).astype(np.float32)
    cols = np.arange(xs.size)
    rows = cut[None, :] + np.arange(strip + 1)[:, None]
    rim = s_lab[rows, cols]
    rim_L = rim[:, :, 0]
    rim_C = np.hypot(rim[:, :, 1] - 128.0, rim[:, :, 2] - 128.0)
    behind_lab = s_lab[cut[None, :] + strip + 3 + np.arange(deep)[:, None], cols]
    behind_L = np.median(behind_lab[:, :, 0], axis=0)
    # Whiteness is closeness to paper white in LAB: the L rise of a chip on a
    # dark border and the chroma drop of one on a light (yellow) border alike.
    paper = np.array([SPECK_PAPER_L, 128.0, 128.0], np.float32)
    rim_W = np.linalg.norm(rim - paper, axis=2)
    border_W = np.linalg.norm(border_lab - paper, axis=1)

    # Baseline from both flanks along the contour, each left of a gap: a chip
    # stands out of both, while the end of a rim line (where a tight crop's
    # cut face gives way to the corner arc) is matched by its bright flank.
    gap = max(2, round(SPECK_GAP_MM * px_per_mm))
    flank = max(5, round((SPECK_WINDOW_MM - SPECK_GAP_MM) * px_per_mm))
    shift = gap + flank // 2

    def flanks(a: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return np.roll(a, shift, axis=-1), np.roll(a, -shift, axis=-1)

    med = _rolling_median(rim_W, flank, "wrap")
    excess = np.minimum(*flanks(med)) - rim_W
    mad = np.maximum(*flanks(_rolling_median(np.abs(rim_W - med), flank, "wrap")))
    cand = excess > np.maximum(SPECK_WEAK_DL, L_MAD_K * mad)
    # The registered cut must have card behind it; a reflection off the slab
    # well a few px outside the card would otherwise register as the cut.
    cand &= ~bg_like[cut[None, :] + np.arange(1, strip + 3 + deep)[:, None], cols].any(axis=0)
    cand &= (rim_L > border_L + L_DELTA_MIN) & (rim_C <= border_C + PAPER_CHROMA_SLACK)
    cand &= rim_L - behind_L > L_DELTA_MIN
    cand &= ~s_glare[rows, cols].astype(bool)
    # The first px or two can be an anti-aliased blend of background and border (bright on light backgrounds).
    mix = border_lab - bg
    for d in range(2):
        u = np.clip(((rim[d] - bg) * mix).sum(-1) / np.maximum((mix * mix).sum(-1), 1e-6), 0.0, 1.0)
        cand[d] &= np.linalg.norm(rim[d] - (bg + u[:, None] * mix), axis=-1) >= BLEND_TOL
    # Positions where background and border can't be told apart have no registered cut.
    cand &= (np.linalg.norm(border_lab - bg, axis=1) > BG_MIN_DIST)[None, :]

    # Paper where border should be: the rim either side of a chip's brightest
    # px, at its depth, is border (a slab-well reflection sits on a rim line
    # that isn't), and it outshines every speck in the border behind it nearby
    # (foil sparkle and print texture are specks everywhere, not just at the cut).
    border_share = np.minimum(*flanks(_rolling_median(border_like[rows, cols].astype(np.float32), flank, "wrap")))
    start_in = np.maximum(*flanks(_rolling_median(border_start, flank, "wrap")))
    reach = shift + flank // 2
    behind_W = np.linalg.norm(behind_lab - paper, axis=2).min(axis=0)
    texture_W = np.lib.stride_tricks.sliding_window_view(np.pad(behind_W, reach, mode="wrap"), 2 * reach + 1).min(
        axis=1
    )

    n, labels, stats, _ = cv2.connectedComponentsWithStats(cand.astype(np.uint8), connectivity=8)
    found: dict[CornerName | EdgeName, tuple[float, list[Rect]]] = {}
    white_px: dict[CornerName | EdgeName, float] = {}
    boxes: dict[CornerName | EdgeName, list[Rect]] = {}
    for k in range(1, n):
        if stats[k, cv2.CC_STAT_AREA] < SPECK_MIN_PX:
            continue
        dd, ss = np.nonzero(labels == k)
        ex = excess[dd, ss]
        peak = int(np.argmax(ex))
        pd, ps = dd[peak], ss[peak]
        # Local, and actually paper: the whitest px is at least halfway from the border to white.
        if ex[peak] < SPECK_STRONG_DL or rim_W[pd, ps] > (1.0 - SPECK_PAPER_FRAC) * border_W[ps]:
            continue
        if border_share[pd, ps] <= 0.5 or texture_W[ps] - rim_W[pd, ps] < SPECK_WEAK_DL:
            continue
        # On the card, not a reflection touching the cut from outside: no part
        # of it sits outside where the border starts either side of it, and
        # nothing bright (neither background nor border) continues it outward
        # past its own blurred fringe.
        depth_t = cut[ss] + dd
        if depth_t.min() < start_in[ps] - 1:
            continue
        if any(outside_bright[: depth_t[ss == c].min() - fringe, c].any() for c in np.unique(ss)):
            continue
        name = names[seg[ps]]
        white_px[name] = white_px.get(name, 0.0) + float(np.clip(ex / SPECK_FULL_DL, 0.0, 1.0).sum())
        bx, by = map_x[rows[dd, ss], ss], map_y[rows[dd, ss], ss]
        x0, y0 = math.floor(bx.min()) - 2, math.floor(by.min()) - 2
        boxes.setdefault(name, []).append(
            Rect(x=x0, y=y0, w=math.ceil(bx.max()) + 3 - x0, h=math.ceil(by.max()) + 3 - y0)
        )
    for name, px in white_px.items():
        found[name] = (1.0 - math.exp(-px / px_per_mm**2 / SPECK_SCALE_MM2), boxes[name])
    return found


def _border_wear(
    bgr: np.ndarray, lines: Lines, px_per_mm: float, slabbed: bool, side: Side, border_confidence: float
) -> tuple[list[WearLocation], list[WearLocation], Surface, list[str]]:
    """Whitening strip + corner silhouette read against the border colour model.

    Two things keep it honest on real photos: the cut is registered locally
    (rectification / slab crops leave the true cut up to ~1 mm behind the
    ideal line, exposing background that reads as "whitened"), and a pixel
    counts only if it is whitened in absolute terms AND stands out from the
    edge's own rim profile at that depth — a line running the whole edge
    (the cut face catching light, a slab well) is geometry, not wear."""
    h, w = bgr.shape[:2]
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    chroma = np.hypot(lab[:, :, 1] - 128.0, lab[:, :, 2] - 128.0)
    strip = max(2, round(STRIP_MM * px_per_mm))
    band = max(strip, round(CORNER_BAND_MM * px_per_mm))
    radius = min(CORNER_RADIUS_MM * px_per_mm, 0.2 * w)
    tol = max(1.0, SILHOUETTE_TOL_MM * px_per_mm)
    sil = max(1.0, SILHOUETTE_DEPTH_MM * px_per_mm)
    search = max(2, round(REG_SEARCH_MM * px_per_mm))
    rim_depth = band + 2
    deep = rim_depth + max(2, round(DEEP_MM * px_per_mm))
    models, bands = _side_models(lab, lines, strip)
    silver = float(np.mean([float(m["C"]) for m in models.values()])) < SILVER_CHROMA
    glare = _glare_mask(bgr, px_per_mm)
    # Whitened-defect density of each border's own interior: textured borders
    # (sparkle / cosmos foil, Japanese backs) set the test off by themselves,
    # and only the rim's excess over that rate is wear.
    null_rate: dict[EdgeName, float] = {}
    for name, (ys, xs) in bands.items():
        # Any bright print counts here (paper_only=False): over-estimating texture only makes the read stricter.
        band_white = _whitened(lab[ys, xs], chroma[ys, xs], models[name], silver, paper_only=False) & ~glare[ys, xs]
        null_area, _ = _defects(band_white, px_per_mm, 0, 0)
        null_rate[name] = null_area * px_per_mm**2 / max(1, band_white.size)
    flags: list[str] = []
    if silver:
        flags.append("low_chroma_border")
    conf = location_confidence(px_per_mm, slabbed, silver=silver and side == "front")
    if border_confidence < UNCERTAIN_BORDER_CONF:
        # The inner line is a guess (full art / cut-off card), so the border
        # colour model may be sampling artwork: halve what a read is worth.
        conf *= 0.5
        flags.append("border_model_uncertain")

    o = lines.outer
    win = math.ceil(radius + band + 2)
    ox0, oy0 = max(0, int(o.left)), max(0, int(o.top))
    ox1, oy1 = min(w, math.ceil(o.right)), min(h, math.ceil(o.bottom))
    corner_windows: dict[CornerName, tuple[int, int, int, int]] = {
        "tl": (ox0, oy0, ox0 + win, oy0 + win),
        "tr": (ox1 - win, oy0, ox1, oy0 + win),
        "br": (ox1 - win, oy1 - win, ox1, oy1),
        "bl": (ox0, oy1 - win, ox0 + win, oy1),
    }
    # Depth of the ideal cut in each edge view, and each edge's along-range.
    cut0: dict[EdgeName, int] = {"top": oy0, "bottom": h - oy1, "left": ox0, "right": w - ox1}
    along: dict[EdgeName, tuple[int, int]] = {
        "top": (ox0 + win, ox1 - win),
        "bottom": (ox0 + win, ox1 - win),
        "left": (oy0 + win, oy1 - win),
        "right": (oy0 + win, oy1 - win),
    }
    reach = search + rim_depth + 1
    edge_windows: dict[EdgeName, tuple[int, int, int, int]] = {
        "top": (ox0 + win, oy0, ox1 - win, oy0 + reach),
        "bottom": (ox0 + win, oy1 - reach, ox1 - win, oy1),
        "left": (ox0, oy0 + win, ox0 + reach, oy1 - win),
        "right": (ox1 - reach, oy0 + win, ox1, oy1 - win),
    }
    corner_sides: dict[CornerName, tuple[EdgeName, EdgeName]] = {
        "tl": ("top", "left"),
        "tr": ("top", "right"),
        "br": ("bottom", "right"),
        "bl": ("bottom", "left"),
    }

    def region(box: tuple[int, int, int, int], outer: Box) -> tuple[slice, slice, np.ndarray]:
        x0, y0, x1, y1 = box
        ys, xs = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        return slice(y0, y1), slice(x0, x1), _rounded_rect_inside_dist(xs, ys, outer, radius)

    # Background model from the corner tips outside the ideal arc.
    tips = []
    for box in corner_windows.values():
        sy, sx, din = region(box, o)
        tips.append(lab[sy, sx][din <= -2 * tol])
    tip_px = np.concatenate(tips) if tips else np.zeros((0, 3), np.float32)
    bg = np.median(tip_px, axis=0) if len(tip_px) >= 20 else None
    if not _cut_in_view(tips, bg, models, corner_sides):
        corners, edges = _unread(UNREAD_CUT_NOTE)
        surface = Surface(assessable=False, score=None, pass_prob=None, note=UNREAD_CUT_NOTE, defect_boxes=[])
        return corners, edges, surface, ["cut_not_visible"]

    baseline_win = max(9, round(BASELINE_MM * px_per_mm))
    rims: dict[EdgeName, _Rim] = {}
    edges: list[WearLocation] = []
    for name in EDGES:
        lab_v, chroma_v, glare_v = _view(lab, name), _view(chroma, name), _view(glare, name)
        a0, a1 = along[name]
        cols = np.arange(a0, a1)
        border_lab = np.asarray(models[name]["lab"])
        mask = np.zeros((h, w), dtype=bool)
        if cols.size < 8:
            rims[name] = _Rim(np.zeros(0), *(np.zeros(rim_depth) for _ in range(4)))
            edges.append(_location(name, 0.0, conf, []))
            continue
        d0 = cut0[name]
        cut = np.zeros(cols.size)
        if bg is not None and float(np.linalg.norm(bg - border_lab)) > BG_MIN_DIST:
            head = lab_v[d0 : d0 + search, a0:a1]
            d_bg = np.linalg.norm(head - bg, axis=2)
            bg_like = (d_bg < np.linalg.norm(head - border_lab, axis=2)) & (d_bg < BG_MATCH_DIST)
            first = np.where(bg_like.all(axis=0), head.shape[0], np.argmin(bg_like, axis=0))
            cut = _rolling_median(first.astype(np.float32), max(3, round(px_per_mm)))
        all_rows = np.clip(d0 + np.round(cut).astype(int) + np.arange(deep)[:, None], 0, lab_v.shape[0] - 1)
        all_cols = np.broadcast_to(cols, all_rows.shape)
        behind_L = np.median(lab_v[all_rows[rim_depth:], all_cols[rim_depth:]][:, :, 0], axis=0)
        behind_C = np.median(chroma_v[all_rows[rim_depth:], all_cols[rim_depth:]], axis=0)
        rows, cols2 = all_rows[:rim_depth], all_cols[:rim_depth]
        rim_lab, rim_C = lab_v[rows, cols2], chroma_v[rows, cols2]
        base_L = _rolling_median(rim_lab[:, :, 0], baseline_win)
        base_C = _rolling_median(rim_C, baseline_win)
        mad_L = np.median(np.abs(rim_lab[:, :, 0] - base_L), axis=1, keepdims=True)
        mad_C = np.median(np.abs(rim_C - base_C), axis=1, keepdims=True)
        rims[name] = _Rim(cut, np.median(base_L, axis=1), np.median(base_C, axis=1), mad_L[:, 0], mad_C[:, 0])

        white = _whitened(rim_lab, rim_C, models[name], silver)
        white &= _relative_white(rim_lab[:, :, 0], rim_C, base_L, base_C, mad_L, mad_C, silver)
        # ...and at the cut, not all the way in: haze and art are bright at every depth.
        zero = np.zeros_like(mad_L)
        white &= _relative_white(rim_lab[:, :, 0], rim_C, behind_L, behind_C, zero, zero, silver)
        white[strip + 1 :] = False
        white &= ~glare_v[rows, cols2]
        if bg is not None:
            white[0] &= ~_on_mix_line(rim_lab[0], bg, border_lab)
        _view(mask, name)[rows[white], cols2[white]] = True
        if glare_v[rows[: strip + 1], cols2[: strip + 1]].mean() > 0.05:
            flags.append(f"glare_{name}")
        x0, y0, x1, y1 = edge_windows[name]
        area, boxes = _defects(mask[y0:y1, x0:x1], px_per_mm, x0, y0)
        area = max(0.0, area - null_rate[name] * (strip + 1) * cols.size / px_per_mm**2)
        if area == 0.0:
            boxes = []
        edges.append(_location(name, 1.0 - math.exp(-area / EDGE_AREA_SCALE_MM2), conf, boxes))

    corners: list[WearLocation] = []
    for name in CORNERS:
        a, b = corner_sides[name]
        # Register the corner on the real cut of its two adjacent edges.
        top_or_bottom, left_or_right = rims[a], rims[b]
        x_end: Literal["lo", "hi"] = "lo" if name in ("tl", "bl") else "hi"
        y_end: Literal["lo", "hi"] = "lo" if name in ("tl", "tr") else "hi"
        dy, dx = top_or_bottom.cut_near(x_end), left_or_right.cut_near(y_end)
        shifted = Box(
            left=o.left + (dx if name in ("tl", "bl") else 0.0),
            right=o.right - (dx if name in ("tr", "br") else 0.0),
            top=o.top + (dy if name in ("tl", "tr") else 0.0),
            bottom=o.bottom - (dy if name in ("bl", "br") else 0.0),
        )
        sy, sx, din = region(corner_windows[name], shifted)
        model = _merge_models(models[a], models[b])
        sub, sub_c = lab[sy, sx], chroma[sy, sx]
        in_band = (din >= 1.0) & (din <= band + 1.0)
        k = np.clip(din.astype(int), 0, rim_depth - 1)
        # Either edge's uniform rim line runs into the corner: take the brighter rim.
        base_L = np.maximum(top_or_bottom.base_L, left_or_right.base_L)
        base_C = np.minimum(top_or_bottom.base_C, left_or_right.base_C)
        mad_L = np.maximum(top_or_bottom.mad_L, left_or_right.mad_L)
        mad_C = np.maximum(top_or_bottom.mad_C, left_or_right.mad_C)
        bad = _whitened(sub, sub_c, model, silver) & in_band
        bad &= _relative_white(sub[:, :, 0], sub_c, base_L[k], base_C[k], mad_L[k], mad_C[k], silver)
        # Bright at the arc, not behind it too (gloss highlights and haze are).
        behind = (din > band + 2.0) & (din <= band + 2.0 + DEEP_MM * px_per_mm)
        if behind.sum() >= 20:
            none = np.zeros(1)
            bad &= _relative_white(
                sub[:, :, 0], sub_c, np.median(sub[:, :, 0][behind]), np.median(sub_c[behind]), none, none, silver
            )
        border_lab = np.asarray(model["lab"])
        separation = float(np.linalg.norm(bg - border_lab)) if bg is not None else 0.0
        if bg is not None and separation > BG_MIN_DIST:
            bad &= ~((din < 2.0) & _on_mix_line(sub, bg, border_lab))
        if bg is not None and separation > SILHOUETTE_MIN_SEP:
            d_bg = np.linalg.norm(sub - bg, axis=2)
            d_border = np.linalg.norm(sub - border_lab, axis=2)
            bg_like = (d_bg < d_border) & (d_bg < BG_MATCH_DIST)
            missing = bg_like & (din >= sil) & (din <= band + 1.0)
            extra = ~bg_like & (din <= -sil) & (d_border < BG_MATCH_DIST)
            bad |= missing | extra
        bad &= ~glare[sy, sx]
        area, boxes = _defects(bad, px_per_mm, sx.start, sy.start)
        expected = 0.5 * (null_rate[a] + null_rate[b]) * float(in_band.sum()) / px_per_mm**2
        area = max(0.0, area - expected)
        if area == 0.0:
            boxes = []
        corners.append(_location(name, 1.0 - math.exp(-area / CORNER_AREA_SCALE_MM2), conf, boxes))

    if bg is not None and px_per_mm >= SPECK_MIN_PX_PER_MM:
        # A chip that was seen is worth what the resolution says: the slab and
        # border-model penalties are for "nothing seen" possibly hiding wear.
        speck_conf = location_confidence(px_per_mm, False, silver=silver and side == "front")
        specks = _contour_specks(lab, glare, o, radius, px_per_mm, bg, models)

        def with_speck(loc: WearLocation) -> WearLocation:
            if loc.location not in specks or specks[loc.location][0] <= loc.score:
                return loc
            score, boxes = specks[loc.location]
            return _location(loc.location, score, max(loc.confidence, speck_conf), boxes + loc.defect_boxes)

        corners = [with_speck(loc) for loc in corners]
        edges = [with_speck(loc) for loc in edges]

    if side == "front":
        surface = Surface(assessable=False, score=None, pass_prob=None, note=FRONT_SURFACE_NOTE, defect_boxes=[])
    else:
        surface = Surface(
            assessable=False,
            score=None,
            pass_prob=None,
            note="Back surface can't be checked: the blue back border wasn't recognised",
            defect_boxes=[],
        )
    return corners, edges, surface, sorted(set(flags))


# ---------------------------------------------------------------------------
# Blue backs: the back condition estimator's internals
# ---------------------------------------------------------------------------

# Back-estimator metrics -> 0..1 scores. Erosion ratios / corner shortfalls of
# ~0.1 are the estimator's own "worn" line (corner_worn_ratio), mapped to the
# grade logistic's 10-midpoint region.
_BACK_RATIO_FULL = 0.3
_PROFILE_DEFECT = 0.25  # per-column erosion that marks a defect box
ESTIMATOR_MIN_PX_PER_MM = 15.0  # the estimator's own domain: flatbed scans run ~24 px/mm
# Located blue-run depth vs the centering lines' border width: beyond this
# relative gap the run has leaked into the (also blue) swirl art.
_BORDER_DEPTH_TOL = 0.35


def _blue_back_wear(
    bgr: np.ndarray, lines: Lines, px_per_mm: float, slabbed: bool
) -> tuple[list[WearLocation], list[WearLocation], Surface, list[str]] | None:
    """Back-estimator read, or None when its border run doesn't match the centering lines."""
    from app.services.condition_estimation import (
        DEFAULT_THRESHOLDS as ET,
    )
    from app.services.condition_estimation import (
        _adaptive_blue_mask,
        _border_scuff,
        _corner_notch,
        _corner_values,
        _edge_wear,
        _locate_border,
        _oriented_views,
        _resize_working,
    )

    h, w = bgr.shape[:2]
    work = _resize_working(bgr, ET)
    wh, ww = work.shape[:2]
    sx, sy = w / ww, h / wh
    lab = cv2.cvtColor(work, cv2.COLOR_BGR2LAB)
    blue = _adaptive_blue_mask(lab, ET)
    views = _oriented_views(blue)
    located = _locate_border(views, wh, ww, ET)
    if located is None:
        return None
    starts, inner_ends, canonical = located
    o, i = lines.outer, lines.inner
    widths = {"top": i.top - o.top, "bottom": o.bottom - i.bottom, "left": i.left - o.left, "right": o.right - i.right}
    for name, width in widths.items():
        scale = sy if name in ("top", "bottom") else sx
        depth = (inner_ends[name] - starts[name]) * scale
        if width <= 0 or abs(depth - width) > _BORDER_DEPTH_TOL * width:
            return None
    edge_ratios, profiles = _edge_wear(views, starts, inner_ends, canonical, ET)
    corner_values, _ = _corner_values(blue, starts, inner_ends, ET)
    notch = _corner_notch(blue, starts, canonical, ET) or {}
    scuffed = _border_scuff(lab, views, starts, inner_ends, ET)
    scuff = scuffed[1] if scuffed else {}
    flags: list[str] = []
    conf = location_confidence(px_per_mm, slabbed)

    # Along-edge trim used by _edge_wear, to map profile positions back to px.
    card_w = max(1, ww - starts["left"] - starts["right"])
    margin = int(ET.corner_radius_frac * card_w) + max(2, canonical // 4)
    trim_lo = {
        "top": starts["left"] + margin,
        "bottom": starts["left"] + margin,
        "left": starts["top"] + margin,
        "right": starts["top"] + margin,
    }

    def to_rect(side: EdgeName, a0: int, a1: int) -> Rect:
        d0, d1 = starts[side], inner_ends[side]
        if side == "top":
            x0, x1, y0, y1 = a0, a1, d0, d1
        elif side == "bottom":
            x0, x1, y0, y1 = a0, a1, wh - d1, wh - d0
        elif side == "left":
            x0, x1, y0, y1 = d0, d1, a0, a1
        else:
            x0, x1, y0, y1 = ww - d1, ww - d0, a0, a1
        return Rect(x=x0 * sx, y=y0 * sy, w=(x1 - x0) * sx, h=(y1 - y0) * sy)

    edges: list[WearLocation] = []
    dw = ET.edge_deep_weight
    for name in EDGES:
        profile = profiles.get(name, np.zeros(0, np.float32))
        p_deep = float(np.percentile(profile, ET.edge_deep_percentile)) if profile.size else 0.0
        erosion = (1.0 - dw) * edge_ratios.get(name, 0.0) + dw * p_deep
        scuff_s = (scuff.get(name, 0.0) - ET.scuff_floor) / (ET.scuff_full - ET.scuff_floor)
        score = float(np.clip(max(erosion / _BACK_RATIO_FULL, scuff_s), 0.0, 1.0))
        boxes: list[Rect] = []
        if profile.size:
            idx = np.flatnonzero(profile > _PROFILE_DEFECT)
            for run in np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1) if idx.size else []:
                if run.size >= 2:
                    lo = trim_lo[name] + int(run[0])
                    boxes.append(to_rect(name, lo, lo + run.size))
        edges.append(_location(name, score, conf, boxes))

    win = int(ET.corner_radius_frac * card_w) + canonical + 8
    l0, t0, r0, b0 = starts["left"], starts["top"], ww - starts["right"], wh - starts["bottom"]
    corner_boxes = {
        "tl": (l0, t0),
        "tr": (r0 - win, t0),
        "br": (r0 - win, b0 - win),
        "bl": (l0, b0 - win),
    }
    corners: list[WearLocation] = []
    for name in CORNERS:
        notch_s = (notch.get(name, 0.0) - ET.notch_flag_px) / (ET.notch_full_px - ET.notch_flag_px)
        score = float(np.clip(max(corner_values.get(name, 0.0) / _BACK_RATIO_FULL, notch_s), 0.0, 1.0))
        x0, y0 = corner_boxes[name]
        boxes = [Rect(x=x0 * sx, y=y0 * sy, w=win * sx, h=win * sy)] if score >= 0.2 else []
        corners.append(_location(name, score, conf, boxes))
    if notch and max(notch.values()) >= ET.notch_flag_px:
        flags.append("corner_notch")

    return corners, edges, _back_surface(bgr, conf), flags


def _back_surface(bgr: np.ndarray, conf: float) -> Surface:
    """Interior creases/scratches from the reference-back diff."""
    from PIL import Image

    from app.services.back_diff import analyze_back

    diff = analyze_back(Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)))
    if diff is None or "diff_noisy" in diff.flags:
        return Surface(
            assessable=False,
            score=None,
            pass_prob=None,
            note="Back surface check unavailable (no reference match for this back / photo too noisy)",
            defect_boxes=[],
        )
    score = min(1.0, diff.line_len / 1.5) if diff.n_lines else 0.0
    note = (
        f"{diff.n_lines} line mark(s) across the back ({diff.line_len:.2f} card widths) — possible crease/scratch"
        if diff.n_lines
        else "No interior creases or scratch lines detected on the back"
    )
    return Surface(
        assessable=True,
        score=round(score, 4),
        pass_prob=round(surface_pass_prob(score, conf), 4),
        note=note,
        defect_boxes=[],
    )


def _unread(note: str) -> tuple[list[WearLocation], list[WearLocation]]:
    """Corners and edges nobody looked at: score 0 at zero confidence, so the grade uses its prior."""
    return [_location(n, 0.0, 0.0, [], note) for n in CORNERS], [_location(n, 0.0, 0.0, [], note) for n in EDGES]


def analyze_wear(
    card_bgr: np.ndarray,
    side: Side,
    lines: Lines,
    px_per_mm: float,
    slabbed: bool,
    *,
    border_confidence: float = 1.0,
    cut_located: bool = True,
) -> tuple[list[WearLocation], list[WearLocation], Surface, list[str]]:
    """Score corners (tl,tr,br,bl), edges (top,right,bottom,left) and the surface of one side.

    ``border_confidence`` is the centering confidence of ``lines``; a low value
    means the border colour model is suspect and the strip reads count for less.
    ``cut_located=False`` (rectify couldn't find the card's cut, e.g. inside a
    slab) and photos under ``MIN_WEAR_PX_PER_MM`` skip the read: the image
    edge there is a slab well or a blur, and "whitening" on it is noise.

    A blue back gets both reads — the back estimator's border-erosion metrics
    and the mm-scaled whitening strip — and each location keeps the worse one:
    erosion is normalised by border depth, so it under-reads a thin whitened
    rim that the strip catches, while the strip can't see scuff/notches.

    The estimator is tuned on unslabbed flatbed scans; on slab photos or
    anything under ``ESTIMATOR_MIN_PX_PER_MM`` its blue-run border finder
    bleeds into the blue swirl art and reads the art as erosion, so there the
    back keeps only the strip read (and the surface diff)."""
    if not cut_located or px_per_mm < MIN_WEAR_PX_PER_MM:
        corners, edges = _unread(UNREAD_CUT_NOTE if not cut_located else UNREAD_RES_NOTE)
        note = "Surface not checked: the card wasn't cleanly located" if not cut_located else UNREAD_RES_NOTE
        surface = Surface(assessable=False, score=None, pass_prob=None, note=note, defect_boxes=[])
        return corners, edges, surface, ["wear_not_read"]
    strip = _border_wear(card_bgr, lines, px_per_mm, slabbed, side, border_confidence)
    if side != "back" or "cut_not_visible" in strip[3] or not is_blue_back(card_bgr):
        return strip
    corners, edges, _surface, flags = strip
    if slabbed or px_per_mm < ESTIMATOR_MIN_PX_PER_MM:
        return corners, edges, _back_surface(card_bgr, location_confidence(px_per_mm, slabbed)), flags
    est = _blue_back_wear(card_bgr, lines, px_per_mm, slabbed)
    if est is None:
        return corners, edges, _surface, [*flags, "back_border_not_located"]
    est_corners, est_edges, est_surface, est_flags = est

    def worse(a: WearLocation, b: WearLocation) -> WearLocation:
        top = a if a.score >= b.score else b
        return top.model_copy(update={"defect_boxes": (a.defect_boxes + b.defect_boxes)[:MAX_BOXES]})

    return (
        [worse(a, b) for a, b in zip(corners, est_corners, strict=True)],
        [worse(a, b) for a, b in zip(edges, est_edges, strict=True)],
        est_surface,
        sorted({*flags, *est_flags}),
    )
