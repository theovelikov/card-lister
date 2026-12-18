"""
Image preprocessing for scanned Pokemon card images.

Handles:
- Card extraction from scan background via edge detection
- Perspective correction for slightly rotated cards
- Artwork region cropping for both standard and full-art layouts
"""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

POKEMON_CARD_ASPECT = 2.5 / 3.5  # width / height ≈ 0.714
ASPECT_TOLERANCE = 0.15

STANDARD_CROP = (0.08, 0.10, 0.92, 0.55)  # (left%, top%, right%, bottom%)
FULLART_CROP = (0.03, 0.05, 0.97, 0.65)


def pil_to_cv2(pil_image: Image.Image) -> np.ndarray:
    rgb = np.array(pil_image.convert("RGB"))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def cv2_to_pil(cv2_image: np.ndarray) -> Image.Image:
    rgb = cv2.cvtColor(cv2_image, cv2.COLOR_BGR2RGB)
    return Image.fromarray(rgb)


_TARGET_MEAN_L = 135
_TARGET_LOW = 10
_TARGET_HIGH = 245
_GAMMA_MIN = 0.6
_GAMMA_MAX = 1.8
_CLAHE_CLIP_MIN = 1.0
_CLAHE_CLIP_MAX = 3.0
_SATURATION_BOOST = 1.10


def normalize_scan(image: Image.Image) -> Image.Image:
    """Normalize a scanned card image to consistent brightness and contrast.

    Always applies proportional correction — images already at target levels
    receive near-identity transforms.
    """
    arr = np.array(image.convert("RGB"))
    lab = cv2.cvtColor(arr, cv2.COLOR_RGB2LAB)
    l_chan = lab[:, :, 0].astype(np.float32)

    p2, p98 = np.percentile(l_chan, [2, 98])
    src_range = max(p98 - p2, 1.0)

    # Percentile-based levels stretch
    l_chan = (l_chan - p2) / src_range * (_TARGET_HIGH - _TARGET_LOW) + _TARGET_LOW
    l_chan = np.clip(l_chan, 0, 255)

    # Gamma correction toward target mean brightness
    current_mean = float(np.mean(l_chan))
    if 1 < current_mean < 254:
        gamma = np.log(_TARGET_MEAN_L / 255.0) / np.log(current_mean / 255.0)
        gamma = float(np.clip(gamma, _GAMMA_MIN, _GAMMA_MAX))
        l_chan = 255.0 * np.power(l_chan / 255.0, gamma)

    lab[:, :, 0] = np.clip(l_chan, 0, 255).astype(np.uint8)

    # Adaptive CLAHE — stronger for flatter histograms
    contrast_ratio = min(src_range / 255.0, 1.0)
    clip_limit = max(_CLAHE_CLIP_MIN, _CLAHE_CLIP_MAX * (1.0 - contrast_ratio))
    clahe = cv2.createCLAHE(clipLimit=clip_limit, tileGridSize=(8, 8))
    lab[:, :, 0] = clahe.apply(lab[:, :, 0])

    enhanced = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)

    # Mild saturation boost to compensate for scanner desaturation
    hsv = cv2.cvtColor(enhanced, cv2.COLOR_RGB2HSV).astype(np.float32)
    hsv[:, :, 1] = np.clip(hsv[:, :, 1] * _SATURATION_BOOST, 0, 255)
    enhanced = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB)

    return Image.fromarray(enhanced)


auto_enhance_scan = normalize_scan


def order_points(pts: np.ndarray) -> np.ndarray:
    """Order points as: top-left, top-right, bottom-right, bottom-left."""
    rect = np.zeros((4, 2), dtype=np.float32)
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[2] = pts[np.argmax(s)]
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]
    rect[3] = pts[np.argmax(diff)]
    return rect


def four_point_transform(image: np.ndarray, pts: np.ndarray) -> np.ndarray:
    """Apply perspective transform to extract the card region."""
    rect = order_points(pts)
    tl, tr, br, bl = rect

    width_a = np.linalg.norm(br - bl)
    width_b = np.linalg.norm(tr - tl)
    max_width = int(max(width_a, width_b))

    height_a = np.linalg.norm(tr - br)
    height_b = np.linalg.norm(tl - bl)
    max_height = int(max(height_a, height_b))

    dst = np.array(
        [
            [0, 0],
            [max_width - 1, 0],
            [max_width - 1, max_height - 1],
            [0, max_height - 1],
        ],
        dtype=np.float32,
    )

    matrix = cv2.getPerspectiveTransform(rect, dst)
    return cv2.warpPerspective(image, matrix, (max_width, max_height))


_EXTRACT_MAX_LONG_EDGE = 1500


def _find_card_contour(cv_img: np.ndarray, *, include_nested: bool = False) -> np.ndarray | None:
    """Find the best 4-corner card contour in a BGR image.

    ``include_nested`` is an orientation-recovery mode for scanner output
    whose bed/frame edge encloses the card.  Normal extraction keeps using
    external contours to avoid mistaking artwork boxes for the whole card.
    """
    h, w = cv_img.shape[:2]
    gray = cv2.cvtColor(cv_img, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)

    edges = cv2.Canny(blurred, 30, 100)

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    edges = cv2.dilate(edges, kernel, iterations=2)
    edges = cv2.erode(edges, kernel, iterations=1)

    retrieval = cv2.RETR_LIST if include_nested else cv2.RETR_EXTERNAL
    contours, _ = cv2.findContours(edges, retrieval, cv2.CHAIN_APPROX_SIMPLE)

    if not contours:
        return None

    min_area = (h * w) * 0.05
    card_contour = None
    max_area = 0
    best_aspect_error = float("inf")

    best_rect_contour = None
    best_rect_area = 0

    for contour in contours:
        area = cv2.contourArea(contour)
        if area < min_area:
            continue

        peri = cv2.arcLength(contour, True)
        approx = cv2.approxPolyDP(contour, 0.02 * peri, True)

        rect = cv2.minAreaRect(contour)
        box_w, box_h = rect[1]
        if box_h == 0:
            continue
        aspect = min(box_w, box_h) / max(box_w, box_h)

        aspect_error = abs(aspect - POKEMON_CARD_ASPECT)
        better_shape = aspect_error < best_aspect_error - 0.005
        same_shape_larger = abs(aspect_error - best_aspect_error) <= 0.005 and area > max_area
        if len(approx) == 4 and (area > max_area if not include_nested else better_shape or same_shape_larger):
            if aspect_error < ASPECT_TOLERANCE:
                card_contour = approx
                max_area = area
                best_aspect_error = aspect_error
        elif len(approx) > 4 and area > best_rect_area and abs(aspect - POKEMON_CARD_ASPECT) < ASPECT_TOLERANCE:
            best_rect_contour = cv2.boxPoints(rect).astype(np.intp)
            best_rect_area = area

    # Fallback: use minAreaRect box for contours with >4 corners (rounded cards)
    if card_contour is None and best_rect_contour is not None:
        card_contour = best_rect_contour.reshape(4, 1, 2)

    if card_contour is None:
        for contour in sorted(contours, key=cv2.contourArea, reverse=True):
            peri = cv2.arcLength(contour, True)
            approx = cv2.approxPolyDP(contour, 0.02 * peri, True)
            if len(approx) == 4:
                card_contour = approx
                break

    return card_contour


def _detect_card_quad(cv_img: np.ndarray) -> np.ndarray | None:
    """Locate the card's four corners in a BGR scan, in original-image pixels.

    Large images have their contour pass run on a downscaled copy (detection is
    scale-insensitive but not free); the returned points are always rescaled back
    to the original resolution so callers can transform or measure at full quality.
    """
    h, w = cv_img.shape[:2]
    long_edge = max(h, w)

    scale = 1.0
    if long_edge > _EXTRACT_MAX_LONG_EDGE:
        scale = _EXTRACT_MAX_LONG_EDGE / long_edge
        small = cv2.resize(cv_img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        card_contour = _find_card_contour(small)
    else:
        card_contour = _find_card_contour(cv_img)

    if card_contour is None:
        return None

    pts = card_contour.reshape(4, 2).astype(np.float32)
    return pts / scale if scale != 1.0 else pts


def card_quad_fractions(image: Image.Image) -> list[list[float]] | None:
    """Locate the card within a scan as four corners in fractions of the image.

    Returns ``[top_left, top_right, bottom_right, bottom_left]``, each ``[x, y]``
    — the same quad ``extract_card_from_scan`` warps, so a caller holding only
    the untouched scan can address points in card space: a fraction of the card
    face rather than of the scan frame. The position of the card inside the
    frame drifts by several percent between scans, which is enough to put a
    tightly cropped region (the collector-number line, say) outside a magnified
    view of it.

    Corners rather than a bounding box because scans land a degree or two off
    square, and a degree is not nothing here: the box of a tilted card is over
    1% taller than the card, and across the width of a magnified crop the tilt
    itself walks a line of text a third of its own height off level.

    When no card-shaped contour is found, falls back to the padding the border
    detector can see (``_inset_quad_fractions``) — a levelled box is a poor quad
    but a far better starting point than the whole frame for anything that
    registers against it. Returns None only when that fails too, leaving the
    caller to treat the whole image as the card.
    """
    cv_img = pil_to_cv2(image)
    h, w = cv_img.shape[:2]
    if w == 0 or h == 0:
        return None
    pts = _detect_card_quad(cv_img)
    if pts is None:
        return _inset_quad_fractions(image, w, h)

    tl, tr, br, bl = order_points(pts)
    card_w = (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2
    card_h = (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2
    if card_w < 50 or card_h < 50:
        return _inset_quad_fractions(image, w, h)
    # Same shape check extraction applies to its warp: a sliver contour means
    # detection failed, and a quad built from it would point nowhere useful.
    aspect = min(card_w, card_h) / max(card_w, card_h)
    if abs(aspect - POKEMON_CARD_ASPECT) > ASPECT_TOLERANCE:
        return _inset_quad_fractions(image, w, h)

    return [[float(x) / w, float(y) / h] for x, y in (tl, tr, br, bl)]


def _inset_quad_fractions(image: Image.Image, w: int, h: int) -> list[list[float]] | None:
    """Fallback quad from the padding around a card that nearly fills the frame.

    When contour detection finds nothing, the caller's remaining option is to
    treat the whole image as the card, which is wrong by however much frame
    there is — and callers that register against the quad (card_alignment) get
    no help at all from a start that far out.

    The insets cap at 0.08, and finding none at all leaves the whole-image
    answer the caller already had — so that case stays None rather than dressing
    a failed detection up as a measurement. The same aspect check applies too: a
    box that isn't card-shaped is a failed read, not a better guess.
    """
    top, right, bottom, left = detect_card_border_insets(image)
    if max(top, right, bottom, left) <= 0:
        return None
    box_w, box_h = (1 - right - left) * w, (1 - bottom - top) * h
    if min(box_w, box_h) < 50:
        return None
    if abs(min(box_w, box_h) / max(box_w, box_h) - POKEMON_CARD_ASPECT) > ASPECT_TOLERANCE:
        return None
    return [
        [left, top],
        [1 - right, top],
        [1 - right, 1 - bottom],
        [left, 1 - bottom],
    ]


def extract_card_from_scan(image: Image.Image) -> Image.Image:
    """
    Detect and extract a single Pokemon card from a scanned image.
    Falls back to returning the original image if no card contour is found.

    For large images, contour detection runs on a downscaled copy and the
    perspective transform is applied at original resolution for quality.
    """
    cv_img = pil_to_cv2(image)
    pts = _detect_card_quad(cv_img)

    if pts is None:
        return image

    warped = four_point_transform(cv_img, pts)

    wh, ww = warped.shape[:2]

    # Validate extraction produced a card-shaped result.  Bad contour
    # detection can produce tiny slivers (e.g. 15×158) that corrupt
    # downstream OCR and hashing — fall back to the original image.
    warped_aspect = min(ww, wh) / max(ww, wh) if max(ww, wh) > 0 else 0
    if abs(warped_aspect - POKEMON_CARD_ASPECT) > ASPECT_TOLERANCE or min(ww, wh) < 50:
        return image

    # Direction is arbitrary; ingest-time orient_scan normally straightens the
    # scan first, so this only fires on legacy/bypass callers.
    if ww > wh:
        warped = cv2.rotate(warped, cv2.ROTATE_90_CLOCKWISE)

    # Second pass: if the aspect ratio is still off (e.g. minAreaRect included
    # background), re-run contour detection on the straightened extraction
    # where the card-vs-background contrast is much higher.
    wh2, ww2 = warped.shape[:2]
    warped_aspect2 = min(ww2, wh2) / max(ww2, wh2)
    if abs(warped_aspect2 - POKEMON_CARD_ASPECT) > 0.03:
        contour2 = _find_card_contour(warped)
        if contour2 is not None:
            pts2 = contour2.reshape(4, 2).astype(np.float32)
            refined = four_point_transform(warped, pts2)
            rh, rw = refined.shape[:2]
            refined_aspect = min(rw, rh) / max(rw, rh) if max(rw, rh) > 0 else 0
            refined_area = rw * rh
            original_area = ww2 * wh2
            if (
                abs(refined_aspect - POKEMON_CARD_ASPECT) < abs(warped_aspect2 - POKEMON_CARD_ASPECT)
                and min(rw, rh) >= 50
                and refined_area >= original_area * 0.6
            ):
                if rw > rh:
                    refined = cv2.rotate(refined, cv2.ROTATE_90_CLOCKWISE)
                warped = refined

    return cv2_to_pil(warped)


def detect_card_border_insets(image: Image.Image) -> tuple[float, float, float, float]:
    """
    Detect background padding around a card that nearly fills the frame.

    Scans inward from each edge using gradient analysis on intensity profiles
    to find where the card border begins.

    Returns (top, right, bottom, left) insets as fractions of image size.
    All values are 0.0 when no padding is detected, capped at 0.08 to avoid
    over-trimming.
    """
    cv_img = pil_to_cv2(image)
    h, w = cv_img.shape[:2]
    gray = cv2.cvtColor(cv_img, cv2.COLOR_BGR2GRAY)

    MAX_INSET = 0.08
    GRAD_THRESHOLD_MIN = 12

    def _find_edge(profile: np.ndarray, max_px: int) -> int:
        if len(profile) < 3:
            return 0
        grad = np.abs(np.diff(profile.astype(np.float64)))
        threshold = max(np.mean(grad) + 2.0 * np.std(grad), GRAD_THRESHOLD_MIN)
        for i, g in enumerate(grad):
            if i >= max_px:
                break
            if g >= threshold:
                return int(i)
        return 0

    scan_h = int(h * MAX_INSET)
    scan_w = int(w * MAX_INSET)
    mid_y0, mid_y1 = int(h * 0.25), int(h * 0.75)
    mid_x0, mid_x1 = int(w * 0.25), int(w * 0.75)

    top_profile = np.mean(gray[:scan_h, mid_x0:mid_x1], axis=1)
    bottom_profile = np.mean(gray[h - scan_h :, mid_x0:mid_x1], axis=1)[::-1]
    left_profile = np.mean(gray[mid_y0:mid_y1, :scan_w], axis=0)
    right_profile = np.mean(gray[mid_y0:mid_y1, w - scan_w :], axis=0)[::-1]

    top_px = _find_edge(top_profile, scan_h)
    bottom_px = _find_edge(bottom_profile, scan_h)
    left_px = _find_edge(left_profile, scan_w)
    right_px = _find_edge(right_profile, scan_w)

    return (
        min(top_px / h, MAX_INSET),
        min(right_px / w, MAX_INSET),
        min(bottom_px / h, MAX_INSET),
        min(left_px / w, MAX_INSET),
    )


def crop_name_region(card_image: Image.Image) -> Image.Image:
    """Crop the card name text region (top of card)."""
    w, h = card_image.size
    left = int(w * 0.06)
    right = int(w * 0.75)
    top = int(h * 0.02)
    bottom = int(h * 0.09)
    return card_image.crop((left, top, right, bottom))


def crop_set_number_region(
    card_image: Image.Image,
    wide: bool = False,
    side: str = "left",
) -> Image.Image:
    """Crop the set number / card number region from the bottom of the card.

    Modern cards (SWSH/SV) have the set number at bottom-left; older cards
    (BW/XY/Generations Radiant Collection) have it at bottom-right.

    When *wide* is True the region is taller to compensate for photos where the
    card doesn't perfectly fill the frame (the number line shifts up relative to
    the image boundary).
    """
    w, h = card_image.size
    if side == "right":
        if wide:
            left = int(w * 0.50)
            right = int(w * 0.99)
            top = int(h * 0.91)
            bottom = min(int(h * 0.995), h)
        else:
            left = int(w * 0.55)
            right = int(w * 0.99)
            top = int(h * 0.93)
            bottom = min(int(h * 0.995), h)
    else:
        if wide:
            left = int(w * 0.01)
            right = int(w * 0.35)
            top = int(h * 0.91)
            bottom = min(int(h * 0.995), h)
        else:
            left = int(w * 0.01)
            right = int(w * 0.30)
            top = int(h * 0.945)
            bottom = min(int(h * 0.995), h)
    return card_image.crop((left, top, right, bottom))


def crop_hp_region(card_image: Image.Image) -> Image.Image:
    """Crop the HP region (top-right of card)."""
    w, h = card_image.size
    left = int(w * 0.70)
    right = int(w * 0.95)
    top = int(h * 0.02)
    bottom = int(h * 0.09)
    return card_image.crop((left, top, right, bottom))


def preprocess_for_ocr(image: Image.Image, scale: float = 3.0) -> Image.Image:
    """Enhance an image region for better OCR accuracy."""
    w, h = image.size
    image = image.resize((int(w * scale), int(h * scale)), Image.LANCZOS)

    cv_img = pil_to_cv2(image)
    gray = cv2.cvtColor(cv_img, cv2.COLOR_BGR2GRAY)

    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(gray)

    _, binary = cv2.threshold(enhanced, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    return Image.fromarray(binary)
