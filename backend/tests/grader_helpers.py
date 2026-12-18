"""Synthetic card photos for the virtual-grader tests.

A card is a solid printed border (with mild noise) around a busy "artwork"
(random overlapping discs), with ~3 mm rounded corners, composited on a plain
background and optionally rotated like a hand-held photo. Border widths are given in px so a
test knows the true centering exactly.
"""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

YELLOW = (238, 204, 58)  # RGB vintage/SWSH border
SILVER = (196, 198, 202)  # RGB SV-era border
GREY_BG = (110, 112, 115)
WHITE = (246, 246, 242)
# Artwork palette kept away from the border colours.
_ART = [(40, 70, 160), (30, 120, 60), (170, 40, 40), (60, 40, 90), (20, 20, 30), (90, 140, 170), (120, 60, 20)]


def card_rgb(
    card_w: int = 630,
    borders: tuple[int, int, int, int] = (30, 30, 30, 30),
    border_color: tuple[int, int, int] = YELLOW,
    seed: int = 7,
) -> tuple[np.ndarray, np.ndarray]:
    """Card pixels (RGB) + its rounded-corner mask. ``borders`` = (left, right, top, bottom) px."""
    rng = np.random.default_rng(seed)
    card_h = round(card_w * 88 / 63)
    left, right, top, bottom = borders
    card = np.array(border_color, np.float32) * np.ones((card_h, card_w, 3), np.float32)
    card += rng.normal(0, 2.5, card.shape)
    art_h, art_w = card_h - top - bottom, card_w - left - right
    art = np.full((art_h, art_w, 3), _ART[0], np.uint8)
    for _ in range(300):
        center = (int(rng.integers(0, art_w)), int(rng.integers(0, art_h)))
        radius = int(rng.integers(card_w // 120 + 2, card_w // 10))
        cv2.circle(art, center, radius, _ART[int(rng.integers(0, len(_ART)))], -1)
    card[top : top + art_h, left : left + art_w] = art + rng.normal(0, 6, art.shape)
    r = round(3.0 * card_w / 63)
    mask = np.zeros((card_h, card_w), np.uint8)
    cv2.rectangle(mask, (r, 0), (card_w - 1 - r, card_h - 1), 255, -1)
    cv2.rectangle(mask, (0, r), (card_w - 1, card_h - 1 - r), 255, -1)
    for cx, cy in ((r, r), (card_w - 1 - r, r), (r, card_h - 1 - r), (card_w - 1 - r, card_h - 1 - r)):
        cv2.circle(mask, (cx, cy), r, 255, -1)
    return np.clip(card, 0, 255).astype(np.uint8), mask


def photo(
    card: np.ndarray,
    mask: np.ndarray,
    *,
    margin: int = 80,
    rotate_deg: float = 0.0,
    bg: tuple[int, int, int] = GREY_BG,
) -> Image.Image:
    """Composite a card onto a background (and rotate the whole shot)."""
    ch, cw = mask.shape
    canvas = np.array(bg, np.float32) * np.ones((ch + 2 * margin, cw + 2 * margin, 3), np.float32)
    region = canvas[margin : margin + ch, margin : margin + cw]
    canvas[margin : margin + ch, margin : margin + cw] = np.where(mask[:, :, None] > 0, card, region)
    canvas = canvas.astype(np.uint8)
    if rotate_deg:
        h, w = canvas.shape[:2]
        m = cv2.getRotationMatrix2D((w / 2, h / 2), rotate_deg, 1.0)
        canvas = cv2.warpAffine(canvas, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=bg)
    return Image.fromarray(canvas, "RGB")


def synthetic_photo(
    card_w: int = 630,
    borders: tuple[int, int, int, int] = (30, 30, 30, 30),
    border_color: tuple[int, int, int] = YELLOW,
    rotate_deg: float = 0.0,
) -> Image.Image:
    card, mask = card_rgb(card_w, borders, border_color)
    return photo(card, mask, rotate_deg=rotate_deg)


def slab_photo(borders: tuple[int, int, int, int] = (30, 30, 30, 30), card_w: int = 630) -> Image.Image:
    """A card in a PSA-style slab (clear body ~0.59 aspect, red/white label on top) on a dark table."""
    card, mask = card_rgb(card_w, borders)
    ch, cw = mask.shape
    sw = round(cw * 1.22)
    sh = round(sw / 0.59)
    slab = np.full((sh, sw, 3), (225, 228, 232), np.uint8)
    label_h = round(sh * 0.17)
    slab[round(sh * 0.03) : label_h, round(sw * 0.05) : round(sw * 0.95)] = (200, 30, 40)
    slab[round(sh * 0.05) : label_h - round(sh * 0.02), round(sw * 0.08) : round(sw * 0.92)] = WHITE
    x0, y0 = (sw - cw) // 2, label_h + (sh - label_h - ch) // 2
    region = slab[y0 : y0 + ch, x0 : x0 + cw]
    slab[y0 : y0 + ch, x0 : x0 + cw] = np.where(mask[:, :, None] > 0, card, region)
    margin = 90
    canvas = np.full((sh + 2 * margin, sw + 2 * margin, 3), (60, 62, 66), np.uint8)
    canvas[margin : margin + sh, margin : margin + sw] = slab
    return Image.fromarray(canvas, "RGB")
