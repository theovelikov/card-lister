import os
import shutil
import time

import numpy as np
import pytest
from PIL import Image

from app.services.scan_shrink import shrink_scans

pytestmark = pytest.mark.skipif(
    not (shutil.which("oxipng") or shutil.which("oxipng", path="/opt/homebrew/bin")),
    reason="oxipng not installed",
)

OLD = time.time() - 2 * 3600


def _scan(path, seed=0):
    """An uncompressed PNG with scan-like noise, aged past the settle window."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    pixels = (rng.integers(0, 16, (200, 150, 3)) + 120).astype(np.uint8)
    Image.fromarray(pixels).save(path, compress_level=0, dpi=(240, 240))
    os.utime(path, (OLD, OLD))
    return path


def _pixels(path):
    with Image.open(path) as im:
        return im.mode, im.size, im.info.get("dpi"), im.tobytes()


def test_recompresses_and_dedupes_without_changing_pixels_or_mtime(tmp_path):
    preview = _scan(tmp_path / "uploads/watcher/box1/img_0001.png")
    raw = _scan(tmp_path / "uploads/sessions/u/s/raw/img_0002.png", seed=1)
    cached = tmp_path / "raw_cache/s-raw/img_0002.png"
    cached.parent.mkdir(parents=True)
    shutil.copy2(raw, cached)
    originals = {p: (_pixels(p), p.stat().st_size, p.stat().st_mtime_ns) for p in (preview, raw, cached)}

    result = shrink_scans(tmp_path, since=0, until=time.time() - 3600)

    assert result["files"] == 3
    assert result["freed_bytes"] > originals[cached][1]  # the duplicate alone
    for path, (pixels, size, mtime_ns) in originals.items():
        assert _pixels(path) == pixels
        assert path.stat().st_size < size
        assert path.stat().st_mtime_ns == mtime_ns
    assert raw.read_bytes() == cached.read_bytes()
    assert not [p for p in tmp_path.rglob(".*") if p.is_file()]  # no temp files left


def test_leaves_files_outside_the_window_alone(tmp_path):
    fresh = _scan(tmp_path / "uploads/watcher/box1/img_0001.png")
    os.utime(fresh, None)  # just written: still settling
    before = fresh.read_bytes()

    assert shrink_scans(tmp_path, since=0, until=time.time() - 3600)["files"] == 0
    assert fresh.read_bytes() == before


def test_jpeg_preview_under_png_name_is_left_alone(tmp_path):
    preview = tmp_path / "uploads" / "watcher" / "w1" / "img_0001.png"
    preview.parent.mkdir(parents=True)
    Image.new("RGB", (150, 200), (120, 130, 140)).save(preview, format="JPEG", quality=92)
    os.utime(preview, (OLD, OLD))
    before = preview.read_bytes()

    shrink_scans(tmp_path, 0, time.time())

    assert preview.read_bytes() == before
