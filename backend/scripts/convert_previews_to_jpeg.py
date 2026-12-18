#!/usr/bin/env python3
"""Re-encode stored PNG scan previews as JPEG, in place, keeping their names.

Enhanced previews under ``data/uploads/`` (watcher/, sessions/, legacy/) were
written as PNG, ~3x the disk of the JPEG eBay gets anyway. New previews are
born JPEG (``scan_image_prep.save_enhanced_preview_from_image``); this converts
the backlog. Paths and mtimes stay the same, so session references, the scan
index and the shrink-job watermark are unaffected, and the static mount reports
the real type from the bytes.

Left alone: ``raw/`` dirs and ``data/raw_cache`` (the lossless scans the
estimators train on), ``uploads/grader``, files touched in the last hour, and
anything that is not an opaque PNG. Byte-identical copies (APFS clones) are
converted once and re-cloned, so they keep sharing one copy on disk.

    python scripts/convert_previews_to_jpeg.py            # dry run: counts + sampled savings
    python scripts/convert_previews_to_jpeg.py --apply
"""

from __future__ import annotations

import argparse
import io
import os
import random
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image

from app.config import DATA_DIR
from app.services.scan_image_prep import PREVIEW_JPEG_QUALITY
from app.services.scan_shrink import _SETTLE_SECONDS, _is_png, _sha256, _swap_in

_PREVIEW_ROOTS = ("watcher", "sessions", "legacy")


def _previews(uploads: Path, until: float) -> list[Path]:
    found = []
    for root in _PREVIEW_ROOTS:
        for dp, dirs, names in os.walk(uploads / root):
            dirs[:] = [d for d in dirs if d != "raw"]
            for name in names:
                path = Path(dp) / name
                if name.startswith("."):
                    continue
                try:
                    if path.stat().st_mtime <= until and _is_png(path):
                        found.append(path)
                except OSError:
                    continue
    return found


def _jpeg_bytes(path: Path) -> bytes | None:
    """The preview as JPEG, or None when it has real transparency."""
    with Image.open(path) as im:
        im.load()
        if im.mode in ("RGBA", "LA") and im.getchannel("A").getextrema()[0] < 255:
            return None
        rgb = im.convert("RGB")
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=PREVIEW_JPEG_QUALITY, subsampling=0)
    return buf.getvalue()


def _convert_group(paths: list[Path]) -> tuple[int, int]:
    """Convert one set of byte-identical previews; returns (files done, bytes freed)."""
    first = paths[0]
    stats = {p: p.stat() for p in paths}
    data = _jpeg_bytes(first)
    if data is None:
        return 0, 0
    tmp = first.with_name(f".{first.name}.jpeg")
    tmp.write_bytes(data)
    with Image.open(tmp) as check, Image.open(first) as orig:
        if check.format != "JPEG" or check.size != orig.size:
            tmp.unlink()
            return 0, 0
    if not _swap_in(tmp, first, clone=False, expect=stats[first]):
        return 0, 0
    done = 1
    for p in paths[1:]:
        done += _swap_in(first, p, clone=True, expect=stats[p])
    # Clones shared one copy before and after, so a group frees what its first file did.
    return done, stats[first].st_size - len(data)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    uploads = DATA_DIR / "uploads"
    files = _previews(uploads, time.time() - _SETTLE_SECONDS)
    print(f"{len(files)} PNG previews, {sum(p.stat().st_size for p in files) / 1e9:.1f} GB as stored")
    if not files:
        return

    if not args.apply:
        sample = random.Random(0).sample(files, min(200, len(files)))
        before = sum(p.stat().st_size for p in sample)
        after = sum(len(_jpeg_bytes(p) or b"") for p in sample)
        print(f"sample of {len(sample)}: JPEG is {after / before:.0%} of PNG size. Re-run with --apply.")
        return

    groups: dict[str, list[Path]] = defaultdict(list)
    with ThreadPoolExecutor(args.workers) as ex:
        for p, digest in zip(files, ex.map(_sha256, files), strict=True):
            groups[digest].append(p)
    print(f"{len(groups)} distinct images")

    done = freed = 0
    started = time.time()
    with ThreadPoolExecutor(args.workers) as ex:
        for i, (n, b) in enumerate(ex.map(_convert_group, groups.values()), 1):
            done += n
            freed += b
            if i % 5000 == 0:
                print(
                    f"  {i}/{len(groups)} images, {freed / 1e9:.1f} GB freed, {time.time() - started:.0f}s", flush=True
                )
    print(f"converted {done} files, freed {freed / 1e9:.1f} GB")


if __name__ == "__main__":
    main()
