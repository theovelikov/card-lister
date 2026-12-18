"""Reference-back registration diff — suggest-only interior line-damage detector.

Every (English) Pokemon card back is the identical print, so a canonical
template built from clean scans lets us subtract the print and look at what's
left. Creases and scratches read as thin BRIGHT line structures in the
residual (broken fibers scatter the scanner light); the pokeball's specular
highlight and print-edge ghosting are excluded via the template's own
per-pixel variance map.

This complements the border-erosion estimator in ``condition_estimation``:
that one sees edge/corner whitening and border-CROSSING creases; this one
sees interior creases and scratches that never touch the border (the class
that made visibly damaged cards grade LP).

Validated on 157 raw Box5-27 backs (2026-07-15): the user-confirmed DMG
multi-crease back fires 7 supported lines (1.23 card-widths total); 126/147
clean backs report zero lines; the remaining hits show real line marks on
visual inspection (light scratches / scanner-fiber artifacts — triage is the
point, the flag is suggest-only).

Template: ``data/back_diff_template.npz`` built by
``scripts/build_back_diff_template.py`` from clean raw backs of the same
scanner. Without a template file this module silently reports nothing.
Non-English backs (different print) fail the alignment-quality gate and are
skipped.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field

import cv2
import numpy as np
from PIL import Image

from app.config import DATA_DIR
from app.services.preprocessing import extract_card_from_scan

logger = logging.getLogger(__name__)

TEMPLATE_PATH = DATA_DIR / "back_diff_template.npz"

# Canonical card raster the template lives in.
CANON_W, CANON_H = 512, 716

# Interior margin: the blue border (~7%) plus slack. Border wear belongs to
# the border-erosion estimator; this detector only scores the interior.
INTERIOR_INSET = 0.10

# Alignment-quality floor (gradient-ECC correlation). Non-card crops and
# non-English backs land far below this.
MIN_ALIGN_CC = 0.85

# Residual outlier gate: per-card robust z (MAD units) over the stable area.
HOT_Z = 4.5
# Template-variance percentile above which a pixel is "unstable" (pokeball
# specular highlight, misregistration-prone spots) and never scored.
STABLE_PCTL = 85.0

# Line integration: dot-chains are dilated, Hough-integrated, then each
# candidate line must be re-supported by the actual hot pixels.
MIN_LINE_FRAC = 0.12  # of canonical width
MAX_LINE_GAP = 18
FAT_SUPPORT = 0.70
# A real crease is a CONNECTED chain of hot pixels; 0.12 let Hough stitch
# scattered residual speckle into fake lines on clean backs.
DOT_SUPPORT = 0.20

# Residual-noise gate: hot pixels on clean well-matched backs run <=0.4% of
# the stable area; print-lot/scan-sharpness mismatch vs the template runs 1%+
# and Hough happily lines up that speckle. Report zero lines (flagged) there.
MAX_HOT_FRAC = 0.008

# Segment merging: Hough emits several near-duplicate segments per physical
# mark (a single short scratch measured as 5 "lines" / 1.19 card-widths,
# indistinguishable from a genuine multi-crease back). Two supported segments
# whose angles are within MERGE_MAX_ANGLE_DEG and whose midpoints sit within
# MERGE_MAX_DIST px of the other's infinite line are the same mark.
MERGE_MAX_ANGLE_DEG = 12.0
MERGE_MAX_DIST = 14.0


@dataclass(frozen=True)
class BackDiffResult:
    n_lines: int  # distinct physical marks (near-duplicate Hough segments merged)
    line_len: float  # total merged line length, in card-widths
    max_line: float  # longest merged line, in card-widths
    align_cc: float
    flags: list[str] = field(default_factory=list)


def _merge_segments(segs: list[tuple[float, float, float, float]]) -> list[float]:
    """Collapse near-duplicate Hough segments into distinct marks.

    Greedy by length: a segment joins an existing mark when its angle matches
    the mark's longest segment and its midpoint lies near that segment's
    infinite line within (extended) extent. Returns each mark's extent length
    in pixels — the span of all member endpoints projected on the mark's axis,
    so five overlapping detections of one scratch count once at its true size.
    """
    segs = sorted(segs, key=lambda s: -np.hypot(s[2] - s[0], s[3] - s[1]))
    clusters: list[dict] = []
    for x1, y1, x2, y2 in segs:
        mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        ang = np.arctan2(y2 - y1, x2 - x1) % np.pi
        joined = False
        for cl in clusters:
            d_ang = abs(ang - cl["ang"])
            d_ang = min(d_ang, np.pi - d_ang)
            if d_ang > np.deg2rad(MERGE_MAX_ANGLE_DEG):
                continue
            ux, uy = cl["u"]
            rx, ry = mx - cl["ox"], my - cl["oy"]
            perp = abs(rx * -uy + ry * ux)
            along = rx * ux + ry * uy
            lo, hi = cl["lo"], cl["hi"]
            if perp <= MERGE_MAX_DIST and lo - MAX_LINE_GAP <= along <= hi + MAX_LINE_GAP:
                for px, py in ((x1, y1), (x2, y2)):
                    t = (px - cl["ox"]) * ux + (py - cl["oy"]) * uy
                    cl["lo"] = min(cl["lo"], t)
                    cl["hi"] = max(cl["hi"], t)
                joined = True
                break
        if not joined:
            length = float(np.hypot(x2 - x1, y2 - y1))
            ux, uy = (x2 - x1) / max(length, 1e-6), (y2 - y1) / max(length, 1e-6)
            t2 = (x2 - x1) * ux + (y2 - y1) * uy
            clusters.append({"ang": ang, "u": (ux, uy), "ox": x1, "oy": y1, "lo": min(0.0, t2), "hi": max(0.0, t2)})
    return [cl["hi"] - cl["lo"] for cl in clusters]


_template_lock = threading.Lock()
_template_cache: tuple[np.ndarray, np.ndarray, np.ndarray] | None | bool = False  # False = not loaded yet


def _load_template() -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """(template, tstd, stable_mask) or None when no template file exists."""
    global _template_cache
    with _template_lock:
        if _template_cache is False:
            try:
                d = np.load(TEMPLATE_PATH)
                template = d["template"].astype(np.float32)
                tstd = d["tstd"].astype(np.float32)
                ys, xs = np.ogrid[:CANON_H, :CANON_W]
                interior = (
                    (ys > CANON_H * INTERIOR_INSET)
                    & (ys < CANON_H * (1 - INTERIOR_INSET))
                    & (xs > CANON_W * INTERIOR_INSET)
                    & (xs < CANON_W * (1 - INTERIOR_INSET))
                )
                stable = interior & (tstd < np.percentile(tstd[interior], STABLE_PCTL))
                _template_cache = (template, tstd, stable)
            except (OSError, KeyError, ValueError):
                _template_cache = None
        return _template_cache or None


def reset_template_cache() -> None:
    global _template_cache
    with _template_lock:
        _template_cache = False


def isolate_canonical(back_image: Image.Image) -> np.ndarray:
    """Card crop resized onto the canonical raster (BGR)."""
    extracted = extract_card_from_scan(back_image)
    card = extracted if extracted is not back_image else back_image
    bgr = cv2.cvtColor(np.asarray(card.convert("RGB")), cv2.COLOR_RGB2BGR)
    return cv2.resize(bgr, (CANON_W, CANON_H), interpolation=cv2.INTER_AREA)


def norm_gray(card_bgr: np.ndarray) -> np.ndarray:
    """Illumination-normalized luminance (divide by heavy blur)."""
    g = cv2.cvtColor(card_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return g / np.maximum(cv2.GaussianBlur(g, (0, 0), 25), 1.0)


def _grad(im: np.ndarray) -> np.ndarray:
    gx = cv2.Sobel(im, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(im, cv2.CV_32F, 0, 1, ksize=3)
    return np.sqrt(gx * gx + gy * gy)


def ecc_align(gray: np.ndarray, ref: np.ndarray) -> tuple[np.ndarray, float] | None:
    """Pyramid homography ECC on gradient images; returns (aligned, cc)."""
    gref, ggray = _grad(ref), _grad(gray)
    (dx, dy), _ = cv2.phaseCorrelate(gref.astype(np.float64), ggray.astype(np.float64))
    warp = np.array([[1, 0, dx], [0, 1, dy], [0, 0, 1]], dtype=np.float32)
    cc = -1.0
    for scale in (0.25, 0.5, 1.0):
        r = cv2.resize(gref, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        g = cv2.resize(ggray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        w = warp.copy()
        w[0, 2] *= scale
        w[1, 2] *= scale
        try:
            cc, w = cv2.findTransformECC(
                r, g, w, cv2.MOTION_HOMOGRAPHY, (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 80, 1e-6), None, 5
            )
        except cv2.error:
            return None
        warp = w.copy()
        warp[0, 2] /= scale
        warp[1, 2] /= scale
        warp[2, 0] *= scale
        warp[2, 1] *= scale
    aligned = cv2.warpPerspective(
        gray, warp, (CANON_W, CANON_H), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE
    )
    return aligned, float(cc)


def analyze_back(back_image: Image.Image) -> BackDiffResult | None:
    """Suggest-only interior line-damage analysis. Never raises.

    Returns ``None`` when no template exists, alignment fails/is poor, or any
    CV error occurs.
    """
    try:
        loaded = _load_template()
        if loaded is None:
            return None
        template, _tstd, stable = loaded

        aligned = ecc_align(norm_gray(isolate_canonical(back_image)), template)
        if aligned is None:
            return None
        g, cc = aligned
        if cc < MIN_ALIGN_CC:
            return None

        resid = g - template
        vals = resid[stable]
        med = float(np.median(vals))
        mad = float(np.median(np.abs(vals - med))) * 1.4826
        z = (resid - med) / max(mad, 1e-4)
        dots = ((z > HOT_Z) & stable).astype(np.uint8) * 255

        hot_frac = float((dots > 0).sum()) / max(int(stable.sum()), 1)
        if hot_frac > MAX_HOT_FRAC:
            return BackDiffResult(n_lines=0, line_len=0.0, max_line=0.0, align_cc=round(cc, 4), flags=["diff_noisy"])

        fat = cv2.dilate(dots, np.ones((5, 5), np.uint8))
        lines = cv2.HoughLinesP(
            fat, 1, np.pi / 360, threshold=30, minLineLength=int(MIN_LINE_FRAC * CANON_W), maxLineGap=MAX_LINE_GAP
        )
        supported: list[tuple[float, float, float, float]] = []
        if lines is not None:
            for x1, y1, x2, y2 in lines[:, 0]:
                length = float(np.hypot(x2 - x1, y2 - y1))
                n = max(int(length), 1)
                xs = np.clip(np.linspace(x1, x2, n).round().astype(int), 0, CANON_W - 1)
                ys = np.clip(np.linspace(y1, y2, n).round().astype(int), 0, CANON_H - 1)
                if float((fat[ys, xs] > 0).mean()) >= FAT_SUPPORT and float((dots[ys, xs] > 0).mean()) >= DOT_SUPPORT:
                    supported.append((float(x1), float(y1), float(x2), float(y2)))
        marks = _merge_segments(supported)

        return BackDiffResult(
            n_lines=len(marks),
            line_len=round(sum(marks) / CANON_W, 4),
            max_line=round(max(marks) / CANON_W, 4) if marks else 0.0,
            align_cc=round(cc, 4),
        )
    except Exception:
        logger.warning("back-diff analysis failed", exc_info=True)
        return None


def build_template(back_images: list[Image.Image], rounds: int = 3) -> tuple[int, float]:
    """Build + save the canonical template from clean back scans.

    Iteratively re-aligns the stack to each round's median so the template
    sharpens instead of inheriting first-pass blur. Returns
    ``(n_stacked, median_cc)`` of the final round.
    """
    grays = [norm_gray(isolate_canonical(img)) for img in back_images]
    if len(grays) < 5:
        raise ValueError(f"need at least 5 clean backs, got {len(grays)}")
    template = grays[0]
    stack: list[np.ndarray] = []
    ccs: list[float] = []
    for rnd in range(rounds):
        stack, ccs = [], []
        gate = 0.55 if rnd == 0 else 0.75
        for g in grays:
            al = ecc_align(g, template)
            if al and al[1] > gate:
                stack.append(al[0])
                ccs.append(al[1])
        if len(stack) < 5:
            raise ValueError(f"round {rnd}: only {len(stack)} backs aligned")
        template = np.median(np.stack(stack), axis=0)
    tstd = np.std(np.stack(stack), axis=0)
    TEMPLATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(TEMPLATE_PATH, template=template, tstd=tstd)
    reset_template_cache()
    return len(stack), float(np.median(ccs))
