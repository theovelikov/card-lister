from __future__ import annotations

import logging
import os
import shutil
import time
from pathlib import Path

logger = logging.getLogger(__name__)

CARRY_OVER = ("cards.db", "cards.db-wal", "cards.db-shm", "card_db.json", "card_images")


def pending_dir(data_dir: Path) -> Path:
    return data_dir.parent / f"{data_dir.name}-restore-pending"


def aside_dir(data_dir: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    candidate = data_dir.parent / f"{data_dir.name}-before-restore-{stamp}"
    suffix = 1
    while candidate.exists():
        candidate = data_dir.parent / f"{data_dir.name}-before-restore-{stamp}-{suffix}"
        suffix += 1
    return candidate


def apply_pending_restore(data_dir: Path) -> Path | None:
    pending = pending_dir(data_dir)
    if not (pending / "manifest.json").is_file():
        return None
    aside = aside_dir(data_dir) if data_dir.exists() else None
    try:
        if aside is not None:
            os.replace(data_dir, aside)
            for name in CARRY_OVER:
                source = aside / name
                if source.exists() and not (pending / name).exists():
                    shutil.move(str(source), str(pending / name))
        (pending / "manifest.json").unlink()
        os.replace(pending, data_dir)
    except OSError:
        logger.exception("Could not apply the pending restore; keeping the current data")
        if aside is not None and aside.exists() and not data_dir.exists():
            for name in CARRY_OVER:
                source = pending / name
                if source.exists() and not (aside / name).exists():
                    shutil.move(str(source), str(aside / name))
            os.replace(aside, data_dir)
        return None
    logger.info("Restored backup into %s; previous data kept at %s", data_dir, aside)
    return aside
