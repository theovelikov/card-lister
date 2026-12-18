from __future__ import annotations

import logging
import os
import shutil
from functools import lru_cache

logger = logging.getLogger(__name__)

os.environ.setdefault("OMP_THREAD_LIMIT", "1")

try:
    import pytesseract
except ImportError:
    pytesseract = None


def _resolve_binary() -> str | None:
    configured = os.environ.get("TESSERACT_CMD", "").strip()
    return shutil.which(configured or "tesseract")


TESSERACT_PATH = _resolve_binary()
TESSERACT_AVAILABLE = pytesseract is not None and TESSERACT_PATH is not None

if pytesseract is not None and TESSERACT_PATH is not None:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_PATH
elif pytesseract is None:
    logger.warning("pytesseract is not installed; OCR is off and cards are identified by image hash only")
else:
    logger.warning("Tesseract was not found; OCR is off and cards are identified by image hash only")


@lru_cache(maxsize=1)
def tesseract_version() -> str | None:
    if not TESSERACT_AVAILABLE:
        return None
    try:
        return str(pytesseract.get_tesseract_version())
    except Exception:
        return None


def tesseract_info() -> dict:
    version = tesseract_version()
    return {"available": version is not None, "version": version, "path": TESSERACT_PATH}
