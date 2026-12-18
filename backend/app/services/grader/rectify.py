"""Card rectification for the virtual grader.

``rectify`` finds the card in a photo (raw, or inside a PSA/BGS/CGC slab) and
perspective-warps it to a portrait image whose edges coincide with the card's
cut edge, at the photo's native resolution (never upsampled; capped at
``MAX_CARD_W`` px wide so a 12 MP photo can't blow up memory). Every later
measurement — centering lines, wear strips, defect boxes — is in this image's
pixel space, and ``px_per_mm`` converts physical tolerances into it.

Corner finding is line-based rather than vertex-based: Pokemon cards have ~3 mm
rounded corners, so polygon-approximation vertices land on the arcs and a quad
through them sits ~0.9 mm inside the true edge — enough to crop the very
whitening and border width the grader measures. Instead each side's edge is
line-fitted (coarse on the detection contour, then refined against the full-res
intensity step) and adjacent lines are intersected into virtual sharp corners.
A card inside a slab is located by ``slab`` instead: there the well around the
card is the stronger rectangle, and only the card's rounded corners tell them apart.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np
from PIL import Image

from app.services.grader.slab import CARD_FOUND_SCORE, RefinedCard, refine_card, slab_card_candidates
from app.services.preprocessing import ASPECT_TOLERANCE, order_points, pil_to_cv2

CARD_W_MM = 63.0
CARD_H_MM = 88.0
CARD_ASPECT = CARD_W_MM / CARD_H_MM

# A detected outer quad whose short/long aspect is further than this from the
# card's is not the card itself (a slab incl. label is ~0.59): search inside it.
SLAB_ASPECT_GAP = 0.06
# Inside a slab the card covers ~half the slab face (PSA: 8.75 of 16.6 in²);
# the art window, the other card-aspect rectangle in there, covers ~0.2.
_NESTED_MIN_AREA_FRAC = 0.3
_NESTED_MAX_AREA_FRAC = 0.92
# The slab label occupies the top ~20%; the card sits below it.
_NESTED_MIN_CENTER_Y_FRAC = 0.2

_DETECT_LONG_EDGE = 1500
# Slab search runs smaller: its line/quad enumeration gains nothing past this.
_SLAB_DETECT_LONG_EDGE = 800
# Centering-confidence cap when the card inside a slab wasn't clearly found.
LOW_SLAB_CONFIDENCE = 0.2
_WELL_SHRINK = 0.92
# Rectified cards are at most this wide (~38 px/mm) — plenty for 0.1 mm wear,
# and it bounds memory/CPU for 12+ MP phone photos.
MAX_CARD_W = 2400
_MIN_AREA_FRAC = 0.05
# Refinement samples per side, spread over the straight part of each edge.
_REFINE_SAMPLES = 80
_REFINE_SPAN = (0.12, 0.88)
_REFINE_MIN_GRAD = 6.0


@dataclass(frozen=True)
class Rectified:
    """A card warped to portrait. ``quad`` is tl,tr,br,bl in source-image px."""

    image: np.ndarray
    px_per_mm: float
    slabbed: bool
    quad: np.ndarray
    flags: list[str] = field(default_factory=list)
    # Upper bound on how much the crop can be trusted (caps centering confidence).
    confidence: float = 1.0


@dataclass(frozen=True)
class _Candidate:
    quad: np.ndarray  # fitted card corners tl,tr,br,bl (virtual sharp corners)
    area: float
    aspect: float  # mean short side / mean long side of the quad


def _edge_contours(bgr: np.ndarray, mode: int) -> list[np.ndarray]:
    """Contours of the dilated Canny edge map (preprocessing's pipeline, per LAB channel).

    Canny runs on L, a and b and the maps are OR-ed: a blue card back on a dark
    table is nearly invisible in grey (L ~47 vs ~60) but obvious in b."""
    lab = cv2.GaussianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB), (5, 5), 0)
    edges = np.zeros(bgr.shape[:2], np.uint8)
    for ch in cv2.split(lab):
        edges |= cv2.Canny(ch, 30, 100)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    edges = cv2.erode(cv2.dilate(edges, kernel, iterations=2), kernel, iterations=1)
    contours, _ = cv2.findContours(edges, mode, cv2.CHAIN_APPROX_NONE)
    return list(contours)


def _quad_aspect(quad: np.ndarray) -> float:
    a = 0.5 * (np.linalg.norm(quad[1] - quad[0]) + np.linalg.norm(quad[2] - quad[3]))
    b = 0.5 * (np.linalg.norm(quad[3] - quad[0]) + np.linalg.norm(quad[2] - quad[1]))
    return float(min(a, b) / max(a, b, 1e-6))


def _quad_ok(quad: np.ndarray | None, w: int, h: int) -> bool:
    """Convex, roughly card-shaped, and not wildly outside the image."""
    if quad is None or not np.isfinite(quad).all():
        return False
    if not cv2.isContourConvex(quad.reshape(-1, 1, 2).astype(np.float32)):
        return False
    margin = 0.1 * max(w, h)
    inside = (quad[:, 0] > -margin) & (quad[:, 0] < w + margin) & (quad[:, 1] > -margin) & (quad[:, 1] < h + margin)
    return bool(inside.all()) and abs(_quad_aspect(quad) - CARD_ASPECT) <= ASPECT_TOLERANCE


def _ransac_line(
    points: np.ndarray, direction: np.ndarray, tol: float, rng: np.random.Generator
) -> tuple[np.ndarray, np.ndarray] | None:
    """Longest straight run among ``points`` running within 20° of ``direction``.

    Edge contours pick up spurs where table grain, shadows or sleeves touch the
    card; a least-squares fit over the band would be dragged by them, the
    consensus line is not."""
    n = len(points)
    if n < 10:
        return None
    i, j = rng.integers(0, n, 300), rng.integers(0, n, 300)
    d = points[j] - points[i]
    length = np.linalg.norm(d, axis=1)
    keep = length > 5
    d = d[keep] / length[keep, None]
    origin = points[i[keep]]
    aligned = np.abs(d @ direction) > np.cos(np.radians(20))
    d, origin = d[aligned], origin[aligned]
    if len(d) == 0:
        return None
    normals = np.stack([-d[:, 1], d[:, 0]], axis=1)
    dist = np.abs(np.einsum("knc,kc->kn", points[None, :, :] - origin[:, None, :], normals))
    best = int((dist < tol).sum(axis=1).argmax())
    inliers = points[dist[best] < tol]
    return _fit_line(inliers) if len(inliers) >= 10 else None


def _fit_quad(contour: np.ndarray, box: np.ndarray, w: int, h: int) -> np.ndarray | None:
    """Card corners from per-side consensus lines over the contour's straight runs."""
    short = min(float(np.linalg.norm(box[1] - box[0])), float(np.linalg.norm(box[3] - box[0])))
    rng = np.random.default_rng(0)
    lines = []
    for a, u, n, length in _side_frames(box):
        rel = contour - a
        t = rel @ u / max(length, 1e-6)
        d = rel @ n
        band = contour[(t > 0.1) & (t < 0.9) & (d > -0.3 * short) & (d < 0.1 * short)]
        line = _ransac_line(band, u, max(2.0, 0.004 * short), rng)
        if line is None:
            return None
        lines.append(line)
    quad = _intersect(lines)
    return quad if _quad_ok(quad, w, h) else None


def _candidates(bgr: np.ndarray, mode: int) -> list[_Candidate]:
    h, w = bgr.shape[:2]
    out: list[_Candidate] = []
    for contour in _edge_contours(bgr, mode):
        if cv2.contourArea(contour) < _MIN_AREA_FRAC * h * w:
            continue
        rect = cv2.minAreaRect(contour)
        rw, rh = rect[1]
        # Loose box pre-filter: spurs can stretch the box well past the card.
        if min(rw, rh) < 1 or abs(min(rw, rh) / max(rw, rh) - CARD_ASPECT) > 2 * ASPECT_TOLERANCE:
            continue
        box = order_points(cv2.boxPoints(rect).astype(np.float32))
        quad = _fit_quad(contour.reshape(-1, 2).astype(np.float32), box, w, h)
        if quad is None:
            quad = box
        out.append(_Candidate(quad, float(cv2.contourArea(quad)), _quad_aspect(quad)))
    return out


def _pick_outer(bgr: np.ndarray) -> _Candidate | None:
    """Largest external card-ish contour (a slab passes too; it's checked later)."""
    shaped = [c for c in _candidates(bgr, cv2.RETR_EXTERNAL) if abs(c.aspect - CARD_ASPECT) <= ASPECT_TOLERANCE]
    return max(shaped, key=lambda c: c.area, default=None)


def _pick_nested(bgr: np.ndarray, outer: _Candidate | None) -> _Candidate | None:
    """Largest card-aspect contour inside ``outer`` (below a slab label)."""
    h, w = bgr.shape[:2]
    if outer is not None:
        x0, y0 = outer.quad.min(axis=0)
        x1, y1 = outer.quad.max(axis=0)
        ref_area = outer.area
    else:
        x0, y0, x1, y1, ref_area = 0.0, 0.0, float(w), float(h), float(w * h)
    best: _Candidate | None = None
    for c in _candidates(bgr, cv2.RETR_LIST):
        if abs(c.aspect - CARD_ASPECT) > SLAB_ASPECT_GAP:
            continue
        if not _NESTED_MIN_AREA_FRAC * ref_area <= c.area <= _NESTED_MAX_AREA_FRAC * ref_area:
            continue
        cx, cy = c.quad.mean(axis=0)
        if not (x0 <= cx <= x1 and y0 + _NESTED_MIN_CENTER_Y_FRAC * (y1 - y0) <= cy <= y1):
            continue
        if best is None or c.area > best.area:
            best = c
    return best


def _is_art_box(bgr: np.ndarray, c: _Candidate) -> bool:
    """Did detection lock onto the artwork frame of a card that fills the photo?

    A card cropped exactly to its cut (common for eBay scans) has no edge at
    the image border, so the largest contour is the art box inside the printed
    border. Tell-tale: a card-shaped image, a thin uniform inset all round, and
    a band just inside the box that is much busier than the inset outside it.
    """
    h, w = bgr.shape[:2]
    if abs(min(h, w) / max(h, w) - CARD_ASPECT) > 0.03:
        return False
    x0, y0 = np.maximum(c.quad.min(axis=0), 0).astype(int)
    x1, y1 = np.minimum(c.quad.max(axis=0), [w, h]).astype(int)
    insets = (x0 / w, y0 / h, (w - x1) / w, (h - y1) / h)
    if not all(0.01 <= f <= 0.12 for f in insets):
        return False
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    skip = max(2, round(0.008 * w))
    band = max(3, round(0.015 * w))
    # Middle 60% of each side only (no corners); a gap either side of the box edge.
    mx0, mx1 = x0 + int(0.2 * (x1 - x0)), x1 - int(0.2 * (x1 - x0))
    my0, my1 = y0 + int(0.2 * (y1 - y0)), y1 - int(0.2 * (y1 - y0))
    inside = [
        lab[y0 + skip : y0 + skip + band, mx0:mx1],
        lab[y1 - skip - band : y1 - skip, mx0:mx1],
        lab[my0:my1, x0 + skip : x0 + skip + band],
        lab[my0:my1, x1 - skip - band : x1 - skip],
    ]
    outside = [
        lab[skip : max(skip, y0 - skip), mx0:mx1],
        lab[min(h - skip, y1 + skip) : h - skip, mx0:mx1],
        lab[my0:my1, skip : max(skip, x0 - skip)],
        lab[my0:my1, min(w - skip, x1 + skip) : w - skip],
    ]
    px_in = np.concatenate([a.reshape(-1, 3) for a in inside])
    px_out = np.concatenate([a.reshape(-1, 3) for a in outside])
    if len(px_out) < 50 or len(px_in) < 50:
        return False
    busy_in, busy_out = _spread(px_in), _spread(px_out)
    return busy_in > max(2.0 * busy_out, busy_out + 8.0)


def _spread(px: np.ndarray) -> float:
    """Robust colour spread: norm of the per-channel MAD."""
    return float(np.linalg.norm(np.median(np.abs(px - np.median(px, axis=0)), axis=0)))


def _side_frames(quad: np.ndarray) -> list[tuple[np.ndarray, np.ndarray, np.ndarray, float]]:
    """Per side (top, right, bottom, left): ``(start, unit_dir, outward_normal, length)``."""
    frames = []
    for i in range(4):
        a, b = quad[i], quad[(i + 1) % 4]
        length = float(np.linalg.norm(b - a))
        u = (b - a) / max(length, 1e-6)
        frames.append((a, u, np.array([u[1], -u[0]], dtype=np.float32), length))
    return frames


def _intersect(lines: list[tuple[np.ndarray, np.ndarray]]) -> np.ndarray | None:
    """Corners tl,tr,br,bl from side lines (point, direction) ordered top,right,bottom,left."""
    corners = []
    for prev, cur in ((3, 0), (0, 1), (1, 2), (2, 3)):
        (p1, d1), (p2, d2) = lines[prev], lines[cur]
        det = d1[0] * -d2[1] - d1[1] * -d2[0]
        if abs(det) < 1e-6:
            return None
        diff = p2 - p1
        t = (diff[0] * -d2[1] - diff[1] * -d2[0]) / det
        corners.append(p1 + t * d1)
    return np.array(corners, dtype=np.float32)


def _fit_line(points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    vx, vy, x0, y0 = cv2.fitLine(points.astype(np.float32), cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
    return np.array([x0, y0], dtype=np.float32), np.array([vx, vy], dtype=np.float32)


def _refine_lines(lab: np.ndarray, quad: np.ndarray, radius: int) -> tuple[list[tuple[np.ndarray, np.ndarray]], int]:
    """Snap each side to the strongest LAB colour step within ``radius`` px of it.

    Returns the lines and how many sides actually refined (the rest keep the
    coarse line — e.g. a white card edge on a white table has no step)."""
    lines = []
    refined = 0
    offsets = np.arange(-radius, radius + 1, dtype=np.float32)
    ts = np.linspace(*_REFINE_SPAN, _REFINE_SAMPLES, dtype=np.float32)
    for a, u, n, length in _side_frames(quad):
        base = a[None, :] + (ts * length)[:, None] * u[None, :]
        pts = base[:, None, :] + offsets[None, :, None] * n[None, None, :]
        prof = cv2.remap(lab, pts[..., 0], pts[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        grad = np.linalg.norm(np.diff(prof, axis=1), axis=2)
        # The OUTERMOST strong step, not the strongest: a whitened edge makes
        # paper->border a bigger step than background->paper, and snapping to
        # it would crop the whitening out of the card.
        row_max = grad.max(axis=1, keepdims=True)
        padded = np.pad(grad, ((0, 0), (1, 1)))
        local_max = (grad >= padded[:, :-2]) & (grad >= padded[:, 2:])
        cand = local_max & (grad >= 0.5 * row_max)
        k = grad.shape[1] - 1 - cand[:, ::-1].argmax(axis=1)
        peak = grad[np.arange(len(k)), k]
        ok = (peak >= _REFINE_MIN_GRAD) & (peak >= 3.0 * np.median(grad, axis=1))
        # Sub-pixel peak by parabola; boundary sits between samples k and k+1.
        km, kp = np.clip(k - 1, 0, grad.shape[1] - 1), np.clip(k + 1, 0, grad.shape[1] - 1)
        g0, g1, g2 = grad[np.arange(len(k)), km], peak, grad[np.arange(len(k)), kp]
        denom = g0 - 2 * g1 + g2
        frac = np.where(np.abs(denom) > 1e-6, 0.5 * (g0 - g2) / np.where(denom == 0, 1, denom), 0.0)
        s = offsets[k] + 0.5 + np.clip(frac, -0.5, 0.5)
        if int(ok.sum()) >= 15:
            edge_pts = base[ok] + s[ok, None] * n[None, :]
            lines.append(_fit_line(edge_pts))
            refined += 1
        else:
            lines.append((a, u))
    return lines, refined


def _cut_off(quad: np.ndarray, w: int, h: int) -> bool:
    """Part of the card may lie outside the photo: a corner beyond the frame or
    touching it (so at least one side runs into the border and its edge, corner
    whitening included, can't be seen)."""
    tol = max(2.0, 0.004 * max(w, h))
    x, y = quad[:, 0], quad[:, 1]
    return bool(((x <= tol) | (y <= tol) | (x >= w - tol) | (y >= h - tol)).any())


def _to_portrait(quad: np.ndarray) -> np.ndarray:
    """Reorder tl,tr,br,bl so the short sides are top/bottom (card upright)."""
    top = np.linalg.norm(quad[1] - quad[0]) + np.linalg.norm(quad[2] - quad[3])
    side = np.linalg.norm(quad[3] - quad[0]) + np.linalg.norm(quad[2] - quad[1])
    return quad if top <= side else quad[[3, 0, 1, 2]]


def _shrink(quad: np.ndarray, factor: float) -> np.ndarray:
    centre = quad.mean(axis=0)
    return (centre + factor * (quad - centre)).astype(np.float32)


def _slab_card(bgr: np.ndarray, extra: list[np.ndarray]) -> tuple[np.ndarray, bool] | None:
    """The card quad (full-res px) inside a slab, and whether its outline was clearly found.

    Rough quads come from the slab search plus ``extra`` (contour candidates);
    each is snapped to the best card-shaped outline nearby (``refine_card``)
    and the most card-like outline wins. Without a clear winner the best guess
    is still returned — never a contour known to be the well — flagged not found."""
    h, w = bgr.shape[:2]
    scale = min(1.0, _SLAB_DETECT_LONG_EDGE / max(h, w))
    small = cv2.resize(bgr, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1 else bgr
    roughs = [card / scale for card in slab_card_candidates(small)] + extra
    # The rough fit can sit on the slab well, which is up to ~10% bigger than
    # the card: also search around a shrunk copy of each.
    roughs += [_shrink(r, _WELL_SHRINK) for r in roughs]
    best: RefinedCard | None = None
    tried: list[np.ndarray] = []
    for rough in roughs:
        size = float(np.linalg.norm(rough[2] - rough[0]))
        if any(float(np.abs(rough - t).max()) < 0.01 * size for t in tried):
            continue
        tried.append(rough)
        hit = refine_card(bgr, rough)
        if hit is not None and (best is None or hit.rank > best.rank):
            best = hit
    if best is None:
        return (roughs[0], False) if roughs else None
    return best.quad, best.score >= CARD_FOUND_SCORE


def rectify(image: Image.Image, *, slab_hint: bool = False) -> Rectified:
    """Locate and straighten the card; see the module docstring.

    Slabs go through ``slab`` (slab outline, the card at its standard place
    inside it, then snapped to the card's rounded-corner outline) — always when
    ``slab_hint`` says the card is slabbed, otherwise when the outer contour
    isn't card-shaped. Contour candidates (outer / nested) join the slab ones.
    Flags: ``card_not_detected`` / ``card_fills_frame`` (whole image used),
    ``card_not_located_in_slab`` (slabbed, but the card's edges weren't clearly
    found: low ``confidence``, lines need checking), ``card_cut_off`` (the card
    touches or crosses the photo border), ``edges_not_refined`` (some side kept
    its coarse line), ``unusual_aspect``.
    """
    bgr = pil_to_cv2(image)
    h, w = bgr.shape[:2]
    scale = min(1.0, _DETECT_LONG_EDGE / max(h, w))
    small = cv2.resize(bgr, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1 else bgr
    flags: list[str] = []
    confidence = 1.0

    outer = _pick_outer(small)
    chosen: np.ndarray | None = outer.quad / scale if outer is not None else None
    chosen_is_outer = True
    slabbed = slab_hint
    in_slab = False
    outer_is_card = outer is not None and abs(outer.aspect - CARD_ASPECT) <= SLAB_ASPECT_GAP
    if slab_hint or not outer_is_card:
        nested = _pick_nested(small, outer)
        contours = [c.quad / scale for c in (outer, nested) if c is not None and abs(c.aspect - CARD_ASPECT) <= 0.05]
        slab_card = _slab_card(bgr, contours)
        if slab_card is not None and (slab_card[1] or slab_hint):
            chosen, chosen_is_outer, in_slab, slabbed = slab_card[0], False, True, True
            if not slab_card[1]:
                flags.append("card_not_located_in_slab")
                confidence = LOW_SLAB_CONFIDENCE
        else:
            if nested is not None:
                chosen, chosen_is_outer = nested.quad / scale, False
                slabbed = slabbed or (outer is not None and not outer_is_card)
            if slab_hint or (nested is None and outer is not None):
                # No slab outline: whatever was found may be the slab's inner well.
                flags.append("card_not_located_in_slab")
                confidence = LOW_SLAB_CONFIDENCE

    whole_image_flag = "card_not_detected"
    if outer is not None and chosen is not None and chosen_is_outer and _is_art_box(small, outer):
        chosen = None
        whole_image_flag = "card_fills_frame"
    if chosen is None:
        full = bgr if h >= w else cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE)
        fh, fw = full.shape[:2]
        if fw > MAX_CARD_W:
            full = cv2.resize(full, (MAX_CARD_W, round(fh * MAX_CARD_W / fw)), interpolation=cv2.INTER_AREA)
            fh, fw = full.shape[:2]
        quad = np.array([[0, 0], [fw, 0], [fw, fh], [0, fh]], dtype=np.float32)
        return Rectified(full, fw / CARD_W_MM, slabbed, quad, [*flags, whole_image_flag], confidence)

    # Bound the working size: a card wider than MAX_CARD_W px is downscaled
    # (INTER_AREA) before refinement and warp; px_per_mm reflects the cap.
    quad = chosen.astype(np.float32)
    card_w = 0.5 * (np.linalg.norm(quad[1] - quad[0]) + np.linalg.norm(quad[2] - quad[3]))
    card_w = min(card_w, 0.5 * (np.linalg.norm(quad[3] - quad[0]) + np.linalg.norm(quad[2] - quad[1])))
    shrink = min(1.0, MAX_CARD_W / max(card_w, 1.0))
    if shrink < 1.0:
        bgr = cv2.resize(bgr, (round(w * shrink), round(h * shrink)), interpolation=cv2.INTER_AREA)
        h, w = bgr.shape[:2]
        quad = quad * shrink
        scale = scale / shrink
    # A slab fit is already snapped to the cut (``refine_card``); refining it
    # again here would pull it onto the well wall just outside the card.
    if not in_slab:
        lab = cv2.GaussianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB), (3, 3), 0).astype(np.float32)
        radius = round(4 / scale) + 4
        lines, refined = _refine_lines(lab, quad, radius)
        fine = _intersect(lines)
        fine_ok = fine is not None and _quad_ok(fine, w, h) and float(np.abs(fine - quad).max()) <= 2 * radius
        if fine is not None and fine_ok:
            quad = fine
        if refined < 4 or not fine_ok:
            flags.append("edges_not_refined")
    if _cut_off(quad, w, h):
        flags.append("card_cut_off")
    quad = _to_portrait(quad)

    out_w = min(MAX_CARD_W, round(0.5 * (np.linalg.norm(quad[1] - quad[0]) + np.linalg.norm(quad[2] - quad[3]))))
    out_h = round(out_w * CARD_H_MM / CARD_W_MM)
    long_side = 0.5 * (np.linalg.norm(quad[3] - quad[0]) + np.linalg.norm(quad[2] - quad[1]))
    if abs(out_w / max(long_side, 1.0) - CARD_ASPECT) > 0.04:
        flags.append("unusual_aspect")
    # Map the corner points to pixel-EDGE coordinates so image column 0 starts
    # exactly at the cut edge (pixel centres sit at +0.5).
    dst = np.array(
        [[-0.5, -0.5], [out_w - 0.5, -0.5], [out_w - 0.5, out_h - 0.5], [-0.5, out_h - 0.5]], dtype=np.float32
    )
    matrix = cv2.getPerspectiveTransform(quad.astype(np.float32), dst)
    # Lanczos keeps the hairline edge detail wear measurement depends on; the
    # output is never larger than the card in the photo, so it only resamples.
    warped = cv2.warpPerspective(bgr, matrix, (out_w, out_h), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE)
    return Rectified(warped, out_w / CARD_W_MM, slabbed, quad, flags, confidence)
