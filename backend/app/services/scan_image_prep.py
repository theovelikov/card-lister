"""Image preprocessing for scanned cards: HEIC conversion and preview copies.

HEIC decoding relies on ``pillow_heif.register_heif_opener()``, called once
in ``app.main``.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image

from app.services.preprocessing import normalize_scan

HEIC_EXTENSIONS = {".heic", ".heif"}

# 4:4:4 chroma keeps card text and set symbols sharp.
PREVIEW_JPEG_QUALITY = 92


def convert_heic_to_jpeg(src: Path) -> Path:
    """Convert a HEIC/HEIF file to JPEG in-place (same directory, .jpg extension).
    Returns the new path, or the original path if not HEIC."""
    if src.suffix.lower() not in HEIC_EXTENSIONS:
        return src
    dest = src.with_suffix(".jpg")
    Image.open(src).convert("RGB").save(str(dest), "JPEG", quality=92)
    return dest


def save_enhanced_preview(src: Path, dest: Path) -> None:
    """Copy an image to dest with auto-contrast enhancement for previews."""
    try:
        img = Image.open(src).convert("RGB")
    except Exception:
        shutil.copy2(src, dest)
        return
    save_enhanced_preview_from_image(img, src, dest)


def save_enhanced_preview_from_image(img: Image.Image, src: Path, dest: Path) -> None:
    """Enhance an already-decoded image; falls back to copying src on failure.

    Always written as JPEG, even when dest keeps the scan's ``.png`` name:
    previews are what eBay gets (as JPEG anyway) and a PNG costs ~3x the disk.
    The raw scans models train on live elsewhere and stay lossless.
    """
    try:
        enhanced = normalize_scan(img)
        enhanced.save(str(dest), format="JPEG", quality=PREVIEW_JPEG_QUALITY, subsampling=0)
    except Exception:
        shutil.copy2(src, dest)


_CLOCKWISE_TRANSPOSE = {
    1: Image.Transpose.ROTATE_270,  # PIL rotations are counter-clockwise
    2: Image.Transpose.ROTATE_180,
    3: Image.Transpose.ROTATE_90,
}


def rotate_image_file(path: Path, quarter_turns: int = 1) -> None:
    """Rotate an image file in place by ``quarter_turns`` * 90° clockwise.

    Rotating in place (same filename) keeps every preview-path convention
    intact — raw-scan name mapping, pair-repair scripts, eBay photo resolution —
    while preserving the full-resolution original, which a client-side canvas
    rotation would otherwise replace with a downsized thumbnail.
    """
    turns = quarter_turns % 4
    if turns == 0:
        return
    with Image.open(path) as img:
        img.load()
        fmt = img.format
        rotated = img.transpose(_CLOCKWISE_TRANSPOSE[turns])
    save_kwargs = {"quality": 95} if (fmt or "").upper() in {"JPEG", "JPG"} else {}
    rotated.save(str(path), format=fmt, **save_kwargs)
