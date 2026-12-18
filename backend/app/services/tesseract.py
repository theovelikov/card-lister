from __future__ import annotations

import logging
import os
import shutil
import sys
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

os.environ.setdefault("OMP_THREAD_LIMIT", "1")

try:
    import pytesseract
except ImportError:
    pytesseract = None

_path: str | None = None


def _install_locations() -> list[Path]:
    if sys.platform == "win32":
        roots = [os.environ.get(name) for name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        dirs = [Path(root) / "Tesseract-OCR" for root in roots[:2] if root]
        if roots[2]:
            dirs.append(Path(roots[2]) / "Programs" / "Tesseract-OCR")
        return [d / "tesseract.exe" for d in dirs]
    return [Path("/opt/homebrew/bin/tesseract"), Path("/usr/local/bin/tesseract"), Path("/usr/bin/tesseract")]


def _resolve_binary() -> str | None:
    configured = os.environ.get("TESSERACT_CMD", "").strip()
    found = shutil.which(configured or "tesseract")
    if found or configured:
        return found
    for candidate in _install_locations():
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _configure() -> None:
    global _path
    _path = _resolve_binary() if pytesseract is not None else None
    if _path is not None:
        pytesseract.pytesseract.tesseract_cmd = _path
    tesseract_version.cache_clear()


def tesseract_available() -> bool:
    return _path is not None


@lru_cache(maxsize=1)
def tesseract_version() -> str | None:
    if _path is None:
        return None
    try:
        return str(pytesseract.get_tesseract_version())
    except (Exception, SystemExit):
        return None


def tesseract_info() -> dict:
    if tesseract_version() is None:
        _configure()
    version = tesseract_version()
    return {"available": version is not None, "version": version, "path": _path}


_configure()
if pytesseract is None:
    logger.warning("pytesseract is not installed; OCR is off and cards are identified by image hash only")
elif _path is None:
    logger.warning("Tesseract was not found; OCR is off and cards are identified by image hash only")
