"""Losslessly shrink newly scanned images in place.

``scan_shrink_loop`` (started from main.py's lifespan) sweeps uploads/ and
raw_cache/ every few hours for scans that landed since the last sweep:

- PNGs are re-encoded with oxipng and swapped in only when the new file
  decodes to exactly the same pixels, size, mode and ICC profile.
- Byte-identical copies (a raw scan saved both under uploads/sessions/*/raw
  and raw_cache/) become APFS clones that share one copy on disk.

Paths, formats and mtimes never change, so nothing that reads the scans can
tell. Files younger than an hour are left for the next sweep, so in-flight
ingests and rotations are never touched.
"""

from __future__ import annotations

import asyncio
import ctypes
import ctypes.util
import hashlib
import logging
import os
import shutil
import subprocess
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from app.config import DATA_DIR

logger = logging.getLogger(__name__)

_WATERMARK_KEY = "scan_shrink_watermark"
_SCAN_ROOTS = ("uploads", "raw_cache")
_SUFFIXES = (".png", ".jpg", ".jpeg")
_SETTLE_SECONDS = 3600

_libc_name = ctypes.util.find_library("c")
_clonefile = getattr(ctypes.CDLL(_libc_name, use_errno=True), "clonefile", None) if _libc_name else None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_png(path: Path) -> bool:
    """Previews are JPEG under a .png name (scan_image_prep), so trust the bytes."""
    with open(path, "rb") as f:
        return f.read(8) == b"\x89PNG\r\n\x1a\n"


def _decoded(path: Path) -> tuple:
    with Image.open(path) as im:
        return im.mode, im.size, im.info.get("icc_profile"), im.tobytes()


def _recompressed(src: Path, oxipng: str) -> Path | None:
    """A smaller, pixel-identical copy of the PNG *src* next to it, or None."""
    tmp = src.with_name(f".{src.name}.shrink")
    tmp.unlink(missing_ok=True)
    cmd = [oxipng, "-q", "-o", "2", "-t", "1", "--strip", "none", "--out", str(tmp), str(src)]
    try:
        ok = subprocess.run(cmd, capture_output=True, timeout=120).returncode == 0
        if ok and tmp.exists() and tmp.stat().st_size < src.stat().st_size and _decoded(tmp) == _decoded(src):
            return tmp
    except (OSError, subprocess.TimeoutExpired, ValueError):
        logger.warning("Could not recompress %s", src, exc_info=True)
    tmp.unlink(missing_ok=True)
    return None


def _swap_in(new: Path, dest: Path, *, clone: bool, expect: os.stat_result) -> bool:
    """Replace *dest* with *new* (moved, or cloned when *clone*), keeping its mtime.

    Refuses when *dest* changed since *expect* was taken, so a rotation that
    lands mid-sweep is never overwritten with the pre-rotation pixels.
    """
    if clone:
        tmp = dest.with_name(f".{dest.name}.clone")
        tmp.unlink(missing_ok=True)
        if _clonefile is None or _clonefile(os.fsencode(new), os.fsencode(tmp), 0) != 0:
            return False
        new = tmp
    st = dest.stat()
    if (st.st_size, st.st_mtime_ns) != (expect.st_size, expect.st_mtime_ns):
        new.unlink(missing_ok=True)
        return False
    os.replace(new, dest)
    os.utime(dest, ns=(st.st_atime_ns, st.st_mtime_ns))
    return True


def _shrink_group(paths: list[Path], oxipng: str | None) -> int:
    """Shrink one set of byte-identical files; returns bytes freed."""
    stats = {p: p.stat() for p in paths}
    before = sum(s.st_size for s in stats.values())
    first = paths[0]
    best = _recompressed(first, oxipng) if oxipng and _is_png(first) else None
    if best and not _swap_in(best, first, clone=False, expect=stats[first]):
        return 0
    after = first.stat().st_size
    for p in paths[1:]:
        if not _swap_in(first, p, clone=True, expect=stats[p]):
            after += p.stat().st_size
    return before - after


def shrink_scans(data_dir: Path, since: float, until: float) -> dict:
    """Shrink scans under *data_dir* whose mtime is in (since, until]."""
    files: list[Path] = []
    for root in _SCAN_ROOTS:
        for dp, _, names in os.walk(data_dir / root):
            for name in names:
                path = Path(dp) / name
                if name.startswith(".") or not name.lower().endswith(_SUFFIXES):
                    continue
                try:
                    if since < path.stat().st_mtime <= until:
                        files.append(path)
                except FileNotFoundError:
                    continue
    # The app may run without Homebrew on PATH (launched from a supervisor).
    oxipng = shutil.which("oxipng") or shutil.which("oxipng", path="/opt/homebrew/bin")
    if oxipng is None:
        logger.warning("oxipng not installed (brew install oxipng); only de-duplicating scans")
    groups: dict[str, list[Path]] = defaultdict(list)
    with ThreadPoolExecutor(4) as ex:
        for p, digest in zip(files, ex.map(_sha256, files), strict=True):
            groups[digest].append(p)
    with ThreadPoolExecutor(4) as ex:
        freed = sum(ex.map(lambda g: _shrink_group(g, oxipng), groups.values()))
    return {"files": len(files), "freed_bytes": freed}


async def maybe_shrink_new_scans() -> dict | None:
    """Sweep scans that settled since the last watermark, then advance it."""
    from app.db.settings_db import get_setting, save_setting

    until = time.time() - _SETTLE_SECONDS
    raw = await asyncio.to_thread(get_setting, _WATERMARK_KEY)
    if raw is None:
        # First run: start from now rather than re-walking the whole archive.
        await asyncio.to_thread(save_setting, _WATERMARK_KEY, str(until))
        return None
    result = await asyncio.to_thread(shrink_scans, DATA_DIR, float(raw), until)
    await asyncio.to_thread(save_setting, _WATERMARK_KEY, str(until))
    if result["files"]:
        logger.info("Scan shrink: %d files, %.1f MB freed", result["files"], result["freed_bytes"] / 1e6)
    return result


async def scan_shrink_loop(check_interval_hours: float = 3.0) -> None:
    """Ticker that keeps new scans losslessly compressed."""
    await asyncio.sleep(600)  # let boot, warmup and any resumed ingest settle
    while True:
        try:
            await maybe_shrink_new_scans()
        except Exception:
            logger.exception("Scan shrink tick failed")
        await asyncio.sleep(check_interval_hours * 3600)
