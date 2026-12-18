"""Locate a card inside a graded slab (PSA / CGC / BGS) photo.

A slab photo holds several nested card-shaped rectangles — the slab's outer
edge, its rim, the inner well the card sits in, the card, the card's printed
frame — so "the largest card-aspect contour" is as likely to be the well as
the card. Slabs are standardised, though: across PSA, CGC and BGS the card is
~0.79 of the slab's width, sits below the label, and the slab itself is ~0.59
short/long. So the card is found in three steps:

1. **Slab** (``_slab_quads``). Near-axis straight lines (Hough over
   orientation-split Canny edges) are combined into quads with slab aspect,
   scored by how much of each side has edge support *and* how little the line
   continues past the corners (a real outline turns at its corners).
2. **Rough card** (``slab_card_candidates``). Each good slab quad is warped to
   an upright canonical slab, where the card edges are axis-aligned steps:
   peaks of median gradient projection profiles, combined with card aspect
   (±3.5%) and width close to 0.79 of the slab. That lands within a few % of
   the card, but can't always tell the card from the well around it.
3. **Card outline** (``refine_card``). Around a rough quad, candidate straight
   edges per side are combined and scored against a card template: straight
   sides, ~3 mm *rounded* corners, and nothing on the stubs into the sharp
   vertex. The well, rim and label are square-cornered; the card isn't.

Photos are assumed upright (label on top): eBay slab photos essentially
always are, and a rotated slab simply isn't found (the caller flags it).
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

CARD_ASPECT = 63.0 / 88.0
SLAB_ASPECT = 0.59
# Short/long of the slab quad as photographed (perspective stretches it).
_SLAB_ASPECT_RANGE = (0.52, 0.68)
_MIN_SLAB_AREA_FRAC = 0.10
# Card width / slab width, measured on PSA, CGC and BGS slabs (0.78-0.80).
CARD_W_FRAC = 0.79
_CARD_W_SIGMA = 0.025
_CARD_ASPECT_TOL = 0.035
# Card-edge search windows in the canonical slab (fractions of width/height).
_WINDOWS = {"left": (0.03, 0.19), "right": (0.81, 0.97), "top": (0.17, 0.40), "bottom": (0.82, 0.99)}
# Rows/columns the profiles are taken over: the card's middle, clear of the label.
_COL_PROFILE_ROWS = (0.45, 0.85)
_ROW_PROFILE_COLS = (0.25, 0.75)
_MIN_PEAK_REL = 1.5  # a card-edge peak stands this far above its window's median
_PEAK_REL_CAP = 6.0

_MAX_TILT = np.radians(20)
_LINES_PER_AXIS = 24
_CANON_W = 360
_GOOD_SLAB_SCORE = 0.7
_MAX_SLABS_TRIED = 8


# ── Lines ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Lines:
    """Near-axis lines: vertical ``x = a + b*y``, horizontal ``y = a + b*x``.

    ``support[i, t]`` is the cumulative count of edge pixels along line i up
    to position t on its free axis (so any stretch's support is a subtraction)."""

    a: np.ndarray
    b: np.ndarray
    support: np.ndarray


def _oriented_edges(bgr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Canny edges (OR over L, a, b) split into near-vertical and near-horizontal."""
    lab = cv2.GaussianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB), (5, 5), 0)
    shape = bgr.shape[:2]
    edges = np.zeros(shape, np.uint8)
    gx, gy, best = np.zeros(shape, np.float32), np.zeros(shape, np.float32), np.zeros(shape, np.float32)
    for ch in cv2.split(lab):
        edges |= cv2.Canny(ch, 30, 100)
        cx = cv2.Sobel(ch, cv2.CV_32F, 1, 0, ksize=3)
        cy = cv2.Sobel(ch, cv2.CV_32F, 0, 1, ksize=3)
        mag = cx * cx + cy * cy
        take = mag > best
        gx[take], gy[take], best[take] = cx[take], cy[take], mag[take]
    tan = float(np.tan(_MAX_TILT))
    ax, ay = np.abs(gx), np.abs(gy)
    vertical = ((edges > 0) & (ay <= tan * ax)).astype(np.uint8)
    horizontal = ((edges > 0) & (ax <= tan * ay)).astype(np.uint8)
    return vertical, horizontal


def _hough(edges: np.ndarray, vertical: bool) -> tuple[np.ndarray, np.ndarray]:
    """Strongest near-axis lines as (a, b), near-duplicates suppressed."""
    h, w = edges.shape
    t = float(_MAX_TILT)
    ranges = [(0.0, t), (np.pi - t, np.pi)] if vertical else [(np.pi / 2 - t, np.pi / 2 + t)]
    found: list[list[float]] = []
    thr = max(20, int(0.1 * min(h, w)))
    for lo, hi in ranges:
        res = cv2.HoughLinesWithAccumulator(edges * 255, 1, np.pi / 360, thr, min_theta=lo, max_theta=hi)
        if res is not None:
            found.extend(res.reshape(-1, 3).tolist())
    found.sort(key=lambda r: -r[2])
    mid = (h if vertical else w) / 2
    near = 0.012 * (w if vertical else h)
    a_out: list[float] = []
    b_out: list[float] = []
    for rho, theta, _votes in found:
        c, s = np.cos(theta), np.sin(theta)
        # x*cos + y*sin = rho, solved for the axis the line runs along.
        a, b = (rho / c, -s / c) if vertical else (rho / s, -c / s)
        pos, ang = a + b * mid, np.arctan(b)
        if any(
            abs(pos - (a2 + b2 * mid)) < near and abs(ang - np.arctan(b2)) < np.radians(3)
            for a2, b2 in zip(a_out, b_out, strict=True)
        ):
            continue
        a_out.append(a)
        b_out.append(b)
        if len(a_out) >= _LINES_PER_AXIS:
            break
    return np.array(a_out, np.float32), np.array(b_out, np.float32)


def _lines(edges: np.ndarray, vertical: bool) -> _Lines:
    a, b = _hough(edges, vertical)
    h, w = edges.shape
    # A 3 px wide band around each line: detection lines are ~1 px off.
    band = cv2.dilate(edges, np.ones((1, 3) if vertical else (3, 1), np.uint8))
    length, across = (h, w) if vertical else (w, h)
    t = np.arange(length)
    pos = np.round(a[:, None] + b[:, None] * t[None, :]).astype(np.int64)
    inside = (pos >= 0) & (pos < across)
    pos = np.clip(pos, 0, across - 1)
    tt = np.broadcast_to(t, pos.shape)
    vals = (band[tt, pos] if vertical else band[pos, tt]).astype(np.float32) * inside
    support = np.concatenate([np.zeros((len(a), 1), np.float32), np.cumsum(vals, axis=1)], axis=1)
    return _Lines(a, b, support)


def _stretch(lines: _Lines, idx: np.ndarray, t0: np.ndarray, t1: np.ndarray) -> np.ndarray:
    """Fraction of [t0, t1] along each line with edge support (off-image counts as none)."""
    last = lines.support.shape[1] - 1
    lo = np.clip(np.round(t0), 0, last).astype(np.int64)
    hi = np.clip(np.round(t1), 0, last).astype(np.int64)
    return (lines.support[idx, hi] - lines.support[idx, lo]) / np.maximum(t1 - t0, 1.0)


def _side_score(lines: _Lines, idx: np.ndarray, t0: np.ndarray, t1: np.ndarray) -> np.ndarray:
    """Support between the corners (ends trimmed for rounding) minus support past them."""
    lo, hi = np.minimum(t0, t1), np.maximum(t0, t1)
    span = hi - lo
    inside = _stretch(lines, idx, lo + 0.08 * span, hi - 0.08 * span)
    past = np.maximum(
        _stretch(lines, idx, lo - 0.14 * span, lo - 0.02 * span),
        _stretch(lines, idx, hi + 0.02 * span, hi + 0.14 * span),
    )
    return np.clip(inside - past, 0.0, 1.0)


# ── Slab quads ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Quad:
    quad: np.ndarray
    score: float
    area: float


def _slab_quads(bgr: np.ndarray) -> list[_Quad]:
    """Every (left, right, top, bottom) line combination forming a slab-shaped quad, scored."""
    h, w = bgr.shape[:2]
    v_edges, h_edges = _oriented_edges(bgr)
    vl, hl = _lines(v_edges, True), _lines(h_edges, False)
    nv, nh = len(vl.a), len(hl.a)
    if nv < 2 or nh < 2:
        return []
    # Intersection of vertical i (x = a + b*y) with horizontal j (y = c + d*x).
    va, vb, ha, hb = vl.a[:, None], vl.b[:, None], hl.a[None, :], hl.b[None, :]
    xs = (va + vb * ha) / (1 - vb * hb)
    ys = ha + hb * xs
    li, ri, ti, bi = (
        g.ravel() for g in np.meshgrid(np.arange(nv), np.arange(nv), np.arange(nh), np.arange(nh), indexing="ij")
    )
    tl = np.stack([xs[li, ti], ys[li, ti]], 1)
    tr = np.stack([xs[ri, ti], ys[ri, ti]], 1)
    br = np.stack([xs[ri, bi], ys[ri, bi]], 1)
    bl = np.stack([xs[li, bi], ys[li, bi]], 1)
    top_w, bot_w = np.linalg.norm(tr - tl, axis=1), np.linalg.norm(br - bl, axis=1)
    left_h, right_h = np.linalg.norm(bl - tl, axis=1), np.linalg.norm(br - tr, axis=1)
    width, height = 0.5 * (top_w + bot_w), 0.5 * (left_h + right_h)
    with np.errstate(divide="ignore", invalid="ignore"):
        aspect = width / height
        ok = (tr[:, 0] > tl[:, 0] + 10) & (br[:, 0] > bl[:, 0] + 10)
        ok &= (bl[:, 1] > tl[:, 1] + 10) & (br[:, 1] > tr[:, 1] + 10)
        ok &= (aspect >= _SLAB_ASPECT_RANGE[0]) & (aspect <= _SLAB_ASPECT_RANGE[1])
        ok &= np.minimum(top_w, bot_w) > 0.8 * np.maximum(top_w, bot_w)
        ok &= np.minimum(left_h, right_h) > 0.8 * np.maximum(left_h, right_h)
    ok &= width * height >= _MIN_SLAB_AREA_FRAC * h * w
    m = 0.03 * max(h, w)
    for p in (tl, tr, br, bl):
        ok &= (p[:, 0] > -m) & (p[:, 0] < w + m) & (p[:, 1] > -m) & (p[:, 1] < h + m)
    keep = np.flatnonzero(ok)
    if keep.size == 0:
        return []
    li, ri, ti, bi = li[keep], ri[keep], ti[keep], bi[keep]
    tl, tr, br, bl = tl[keep], tr[keep], br[keep], bl[keep]
    sides = np.stack(
        [
            _side_score(hl, ti, tl[:, 0], tr[:, 0]),
            _side_score(vl, ri, tr[:, 1], br[:, 1]),
            _side_score(hl, bi, bl[:, 0], br[:, 0]),
            _side_score(vl, li, tl[:, 1], bl[:, 1]),
        ],
        axis=1,
    )
    score = sides.mean(axis=1) * np.minimum(1.0, sides.min(axis=1) / 0.4)
    area = (width * height)[keep]
    order = np.argsort(-score)[:2000]
    return [_Quad(np.array([tl[k], tr[k], br[k], bl[k]], np.float32), float(score[k]), float(area[k])) for k in order]


def _distinct(quads: list[_Quad], limit: int) -> list[_Quad]:
    """Up to ``limit`` quads, skipping near-copies (corners within 2% of the diagonal)."""
    out: list[_Quad] = []
    for q in quads:
        diag = float(np.linalg.norm(q.quad[2] - q.quad[0]))
        if all(float(np.abs(q.quad - o.quad).max()) > 0.02 * diag for o in out):
            out.append(q)
            if len(out) >= limit:
                break
    return out


# ── Card inside a slab ───────────────────────────────────────────────────────


def _step_gradients(bgr: np.ndarray, half: int = 2) -> tuple[np.ndarray, np.ndarray]:
    """LAB colour step across ±``half`` px along x and y (edge at the pixel boundary).

    ``gx[y, x]`` is the step from px ``x - half + 1`` to ``x + half``, so a
    boundary between px x and x+1 peaks at index x. A wider step than a 1 px
    difference: a slabbed card's cut is often a soft 3-5 px ramp (the card
    edge seen through plastic) next to the well's crisp moulded edge, and a
    1 px difference would always prefer the well."""
    lab = cv2.GaussianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32), (3, 3), 0)
    pad = cv2.copyMakeBorder(lab, half, half, half, half, cv2.BORDER_REPLICATE)
    h, w = lab.shape[:2]
    gx = np.linalg.norm(pad[half : half + h, 2 * half : 2 * half + w] - pad[half : half + h, 1 : 1 + w], axis=2)
    gy = np.linalg.norm(pad[2 * half : 2 * half + h, half : half + w] - pad[1 : 1 + h, half : half + w], axis=2)
    return gx, gy


def _peaks(profile: np.ndarray, lo: int, hi: int) -> tuple[np.ndarray, np.ndarray]:
    """Local maxima of ``profile[lo:hi]`` standing ``_MIN_PEAK_REL`` over the window median."""
    lo, hi = max(1, lo), min(len(profile) - 1, hi)
    seg = profile[lo:hi]
    if len(seg) < 3:
        return np.zeros(0, np.int64), np.zeros(0, np.float32)
    left = np.concatenate([[-1.0], seg[:-1]])
    right = np.concatenate([seg[1:], [-1.0]])
    idx = np.flatnonzero((seg >= left) & (seg >= right)) + lo
    rel = profile[idx] / (float(np.median(seg)) + 1.0)
    keep = rel >= _MIN_PEAK_REL
    return idx[keep], np.minimum(rel[keep], _PEAK_REL_CAP)


def _card_in_slab(bgr: np.ndarray, slab: np.ndarray) -> tuple[float, np.ndarray] | None:
    """Best card quad inside ``slab`` (in ``bgr`` px) and its score, or None."""
    cw, ch = _CANON_W, round(_CANON_W / SLAB_ASPECT)
    dst = np.array([[0, 0], [cw, 0], [cw, ch], [0, ch]], np.float32)
    matrix = cv2.getPerspectiveTransform(slab.astype(np.float32), dst)
    canon = cv2.warpPerspective(bgr, matrix, (cw, ch), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    lab = cv2.GaussianBlur(cv2.cvtColor(canon, cv2.COLOR_BGR2LAB).astype(np.float32), (3, 3), 0)
    gx = cv2.blur(np.linalg.norm(np.diff(lab, axis=1, append=lab[:, -1:]), axis=2), (3, 1))
    gy = cv2.blur(np.linalg.norm(np.diff(lab, axis=0, append=lab[-1:]), axis=2), (1, 3))
    # Median over the band: a card edge runs through every row, text and art don't.
    px = np.median(gx[int(_COL_PROFILE_ROWS[0] * ch) : int(_COL_PROFILE_ROWS[1] * ch)], axis=0)
    py = np.median(gy[:, int(_ROW_PROFILE_COLS[0] * cw) : int(_ROW_PROFILE_COLS[1] * cw)], axis=1)
    found = {}
    for side, (lo, hi) in _WINDOWS.items():
        profile, n = (px, cw) if side in ("left", "right") else (py, ch)
        found[side] = _peaks(profile, int(lo * n), int(hi * n))
        if len(found[side][0]) == 0:
            return None
    (xl, sl), (xr, sr), (yt, st), (yb, sb) = found["left"], found["right"], found["top"], found["bottom"]
    widths = (xr[None, :] - xl[:, None]).astype(np.float32)  # (left, right)
    heights = (yb[None, :] - yt[:, None]).astype(np.float32)  # (top, bottom)
    width_prior = np.exp(-0.5 * ((widths / cw - CARD_W_FRAC) / _CARD_W_SIGMA) ** 2)
    x_strength = sl[:, None] + sr[None, :]
    y_strength = st[:, None] + sb[None, :]
    aspect = widths.reshape(-1, 1) / np.maximum(heights.reshape(1, -1), 1.0)
    score = (x_strength.reshape(-1, 1) + y_strength.reshape(1, -1)) / 4 * width_prior.reshape(-1, 1)
    score = np.where(np.abs(aspect / CARD_ASPECT - 1) <= _CARD_ASPECT_TOL, score, -1.0)
    k = int(score.argmax())
    if score.flat[k] <= 0:
        return None
    i, j = divmod(k, score.shape[1])
    li, ri = divmod(i, len(xr))
    ti, bi = divmod(j, len(yb))
    x0, x1, y0, y1 = float(xl[li]), float(xr[ri]), float(yt[ti]), float(yb[bi])
    # Profile index k is the step between px k and k+1: the edge sits at k + 0.5.
    box = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], np.float32) + 0.5
    card = cv2.perspectiveTransform(box[None], np.linalg.inv(matrix))[0]
    return float(score.flat[k]), card


def slab_card_candidates(bgr: np.ndarray, limit: int = 4) -> list[np.ndarray]:
    """Rough card quads from the slab search, strongest card-edge profile first (see the module docstring).

    One per distinct slab outline. Each is only within a few % of the card (the
    slab well and the card are both close to the standard size, and a sheared
    outline shears its card) and needs ``refine_card``."""
    quads = _slab_quads(bgr)
    good = [q for q in quads if q.score >= _GOOD_SLAB_SCORE] or quads[:20]
    good.sort(key=lambda q: -q.area)
    fits = [(slab, hit) for slab in _distinct(good, _MAX_SLABS_TRIED) if (hit := _card_in_slab(bgr, slab.quad))]
    fits.sort(key=lambda f: -f[1][0])
    return [hit[1] for _slab, hit in fits[:limit]]


# ── Card outline refinement ──────────────────────────────────────────────────

_FRAME_W = 480  # card width in the refinement frame, px
_REACH = 0.06  # each side is searched this far (of card width) around the rough one
_SIDE_SPAN = (0.12, 0.88)  # of each side: clear of the rounded corners
_SLOPES = np.linspace(-0.03, 0.03, 13)  # residual tilt of a side in the frame (~±1.7°)
_CANDIDATES_PER_SIDE = 6
_MIN_CANDIDATE_GAP = 2.0  # frame px between a side's candidate lines
# Card corner radii to try, of card width (~2-3 mm on a 63 mm card).
_CORNER_RADII = (0.03, 0.04, 0.05)
# Aspect gates: loose in the frame (the rough quad may be the well, whose own
# aspect stretches the frame), strict on the result in photo px.
_FRAME_ASPECT_TOL = 0.08
_REFINED_ASPECT_TOL = 0.035
# Edge evidence saturates at this fraction of the frame's 90th-percentile gradient,
# so a card's soft cut counts as fully as the slab well's crisp moulded wall.
_EVIDENCE_REF = 0.6
# Template score (sides + arcs - stubs, 0..2) at which the card counts as found.
CARD_FOUND_SCORE = 1.4
_SKEW_WEIGHT = 2.0  # rank penalty per radian of non-parallel opposite sides


@dataclass(frozen=True)
class _EdgeLine:
    """A side's edge in the frame: ``pos = d + k * (t - mid)`` along that side's axis."""

    d: float
    k: float


def _side_candidates(grad: np.ndarray, rough: float, span: tuple[float, float], reach: float) -> list[_EdgeLine]:
    """The strongest straight edges within ``reach`` px of ``rough`` in an (along, across) gradient map.

    ``grad[t, x]``: t runs along the side, x across it. Strength is the median
    gradient along the line, so a card edge (continuous) beats text and art."""
    t = np.arange(int(span[0]), int(span[1]))
    mid = 0.5 * (span[0] + span[1])
    offsets = np.arange(rough - reach, rough + reach, 0.5)
    xs = offsets[None, :, None] + _SLOPES[:, None, None] * (t[None, None, :] - mid)  # (slope, offset, t)
    xi = np.clip(np.round(xs).astype(np.int64), 0, grad.shape[1] - 1)
    strength = np.median(grad[t[None, None, :], xi], axis=2)
    best_k = strength.argmax(axis=0)
    profile = strength[best_k, np.arange(len(offsets))]
    padded = np.pad(profile, 1, constant_values=-1.0)
    peaks = np.flatnonzero((profile >= padded[:-2]) & (profile >= padded[2:]))
    out: list[_EdgeLine] = []
    for i in peaks[np.argsort(-profile[peaks])]:
        if all(abs(offsets[i] - o.d) >= _MIN_CANDIDATE_GAP for o in out):
            out.append(_EdgeLine(float(offsets[i]), float(_SLOPES[best_k[i]])))
            if len(out) >= _CANDIDATES_PER_SIDE:
                break
    return out


def _sample(grad: np.ndarray, pts: np.ndarray) -> np.ndarray:
    h, w = grad.shape
    xi = np.clip(np.round(pts[..., 0]).astype(np.int64), 0, w - 1)
    yi = np.clip(np.round(pts[..., 1]).astype(np.int64), 0, h - 1)
    return grad[yi, xi]


def _directional(gx: np.ndarray, gy: np.ndarray, pts: np.ndarray, normal: np.ndarray) -> np.ndarray:
    """Edge evidence at ``pts`` for an edge whose normal is ``normal`` (broadcast)."""
    return np.abs(normal[..., 0]) * _sample(gx, pts) + np.abs(normal[..., 1]) * _sample(gy, pts)


def template_scores(gx: np.ndarray, gy: np.ndarray, quads: np.ndarray, ref: float) -> np.ndarray:
    """How card-like each quad's outline is: ``sides + arcs - stubs``, each 0..1.

    ``quads`` is (n, 4, 2) tl, tr, br, bl. *sides*: edge evidence along each
    side's straight part. *arcs*: evidence along 3 mm-ish rounded corners,
    oriented radially. *stubs*: evidence on the straight segments running into
    each sharp vertex, where a card (rounded) has none but the slab well, rim
    and label (square) all do — this is what tells the card from the well
    around it. Evidence saturates at ``ref`` so crisp plastic edges can't
    outvote a soft card cut."""
    nxt = np.roll(quads, -1, axis=1)
    d = nxt - quads
    length = np.linalg.norm(d, axis=2, keepdims=True)
    u = d / np.maximum(length, 1e-6)  # side i runs P_i -> P_i+1
    normal = np.stack([u[..., 1], -u[..., 0]], -1)  # outward (clockwise quad, y down)
    width = 0.5 * (length[:, 0, 0] + length[:, 2, 0])
    r_max = _CORNER_RADII[-1] * width
    frac = (r_max[:, None] / length[..., 0])[..., None]
    t = frac + np.linspace(0, 1, 40)[None, None, :] * (1 - 2 * frac)  # (n, 4, 40)
    pts = quads[:, :, None, :] + t[..., None] * d[:, :, None, :]
    side_ev = np.minimum(1.0, _directional(gx, gy, pts, normal[:, :, None, :]) / ref)
    sides = side_ev.mean(axis=(1, 2))
    phi = np.radians(np.linspace(10, 80, 8))[None, :, None]
    stub_s = np.linspace(0.0, 0.5, 4)[None, :, None]
    best = np.full(len(quads), -np.inf)
    for radius_frac in _CORNER_RADII:
        r = (radius_frac * width)[:, None, None]
        arcs, stubs = [], []
        for i in range(4):
            vertex = quads[:, i, None, :]
            n_in, n_out = normal[:, i - 1, None, :], normal[:, i, None, :]  # sides ending / starting here
            u_in, u_out = u[:, i - 1, None, :], u[:, i, None, :]
            radial = np.cos(phi) * n_in + np.sin(phi) * n_out
            centre = vertex - r * n_in - r * n_out
            arcs.append(np.minimum(1.0, _directional(gx, gy, centre + r * radial, radial) / ref).mean(axis=1))
            s = stub_s * r
            ev_in = _directional(gx, gy, vertex - s * u_in, n_in)
            ev_out = _directional(gx, gy, vertex + s * u_out, n_out)
            stubs.append(np.minimum(1.0, 0.5 * (ev_in + ev_out) / ref).mean(axis=1))
        best = np.maximum(best, np.mean(arcs, axis=0) - np.mean(stubs, axis=0))
    return sides + best


@dataclass(frozen=True)
class RefinedCard:
    quad: np.ndarray  # tl, tr, br, bl in the searched image's px
    score: float  # template_scores; >= CARD_FOUND_SCORE is a clear card outline
    rank: float  # score minus a shape penalty: what candidates are compared by


def _skew_penalty(quads: np.ndarray) -> np.ndarray:
    """Angle (rad) between opposite sides, summed over both pairs, per quad.

    A card seen in perspective keeps opposite sides within a few degrees of
    parallel; an outline sheared onto a slab clip or label edge doesn't."""
    d = np.roll(quads, -1, axis=1) - quads  # sides top, right, bottom(reversed), left(reversed)
    ang = np.arctan2(d[..., 1], d[..., 0])

    def gap(a: np.ndarray, b: np.ndarray) -> np.ndarray:  # direction-free angle difference
        return np.abs((a - b + np.pi / 2) % np.pi - np.pi / 2)

    return gap(ang[:, 0], ang[:, 2]) + gap(ang[:, 1], ang[:, 3])


def refine_card(bgr: np.ndarray, rough: np.ndarray) -> RefinedCard | None:
    """Snap a rough card quad (within ~5% of the card) onto the card's cut edges.

    In a frame where ``rough`` is an upright card rectangle, each side gets a
    few candidate straight edges nearby (the slab well wall, the cut and the
    printed frame all qualify); every card-aspect combination is scored with
    ``template_scores``, less ``_SKEW_WEIGHT`` x ``_skew_penalty``, and the
    best wins. None when no card-shaped combination exists."""
    fw = _FRAME_W
    fh = round(fw / CARD_ASPECT)
    m = round((_REACH + 0.06) * fw)
    dst = np.array([[m, m], [m + fw, m], [m + fw, m + fh], [m, m + fh]], np.float32)
    matrix = cv2.getPerspectiveTransform(rough.astype(np.float32), dst)
    # Pre-shrink so the warp samples a card ~_FRAME_W px wide (no aliasing).
    rough_w = 0.5 * (np.linalg.norm(rough[1] - rough[0]) + np.linalg.norm(rough[2] - rough[3]))
    src, src_matrix = bgr, matrix
    if rough_w > 1.5 * fw:
        f = fw / rough_w
        src = cv2.resize(bgr, (round(bgr.shape[1] * f), round(bgr.shape[0] * f)), interpolation=cv2.INTER_AREA)
        src_matrix = matrix @ np.diag([1 / f, 1 / f, 1.0])
    size = (fw + 2 * m, fh + 2 * m)
    frame = cv2.warpPerspective(src, src_matrix, size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    gx, gy = _step_gradients(frame)
    reach = _REACH * fw
    span_v = (m + _SIDE_SPAN[0] * fh, m + _SIDE_SPAN[1] * fh)
    span_h = (m + _SIDE_SPAN[0] * fw, m + _SIDE_SPAN[1] * fw)
    mid_v, mid_h = 0.5 * sum(span_v), 0.5 * sum(span_h)
    # Candidates are gradient indices (step between px k and k+1 peaks at k).
    left = _side_candidates(gx, m, span_v, reach)
    right = _side_candidates(gx, m + fw, span_v, reach)
    top = _side_candidates(gy.T, m, span_h, reach)
    bottom = _side_candidates(gy.T, m + fh, span_h, reach)
    if not (left and right and top and bottom):
        return None
    combos = np.array(
        [(a.d, a.k, b.d, b.k, c.d, c.k, e.d, e.k) for a in left for b in right for c in top for e in bottom]
    )
    lx, lk, rx, rk, ty, tk, by, bk = combos.T
    keep = np.abs((rx - lx) / np.maximum(by - ty, 1.0) / CARD_ASPECT - 1) <= _FRAME_ASPECT_TOL
    if not keep.any():
        return None
    lx, lk, rx, rk, ty, tk, by, bk = (c[keep] for c in (lx, lk, rx, rk, ty, tk, by, bk))

    def corner(vx: np.ndarray, vk: np.ndarray, hy: np.ndarray, hk: np.ndarray) -> np.ndarray:
        # x = vx + vk (y - mid_v);  y = hy + hk (x - mid_h)
        x = (vx + vk * (hy - hk * mid_h - mid_v)) / (1 - vk * hk)
        return np.stack([x, hy + hk * (x - mid_h)], axis=1)

    quads = np.stack(
        [corner(lx, lk, ty, tk), corner(rx, rk, ty, tk), corner(rx, rk, by, bk), corner(lx, lk, by, bk)], axis=1
    )
    # Card aspect measured in photo px (perspective roughly cancels in the side ratios).
    inv = np.linalg.inv(matrix)
    photo = cv2.perspectiveTransform((quads + 0.5).reshape(1, -1, 2).astype(np.float32), inv)[0].reshape(-1, 4, 2)
    sides = np.linalg.norm(np.roll(photo, -1, axis=1) - photo, axis=2)
    aspect = (sides[:, 0] + sides[:, 2]) / np.maximum(sides[:, 1] + sides[:, 3], 1e-6)
    ok = np.abs(aspect / CARD_ASPECT - 1) <= _REFINED_ASPECT_TOL
    if not ok.any():
        return None
    quads, photo = quads[ok], photo[ok]
    gx = cv2.dilate(gx, np.ones((3, 3), np.uint8))
    gy = cv2.dilate(gy, np.ones((3, 3), np.uint8))
    ref = _EVIDENCE_REF * float(np.percentile(np.maximum(gx, gy), 90)) + 1e-3
    scores = template_scores(gx, gy, quads, ref)
    ranks = scores - _SKEW_WEIGHT * _skew_penalty(photo)
    i = int(ranks.argmax())
    # Gradient index k is the boundary between px k and k+1 (frame coordinate k + 0.5, as mapped above).
    return RefinedCard(photo[i], float(scores[i]), float(ranks[i]))
