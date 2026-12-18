"""Rebuild Box7-13 after img_0175 was finalized without its back scan."""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path

import app.db.inventory_db  # noqa: F401  # initialize before settings_db's deferred import
from app.config import DATA_DIR
from app.db import watcher_db
from app.db.session_store_db import _build_summary, _get_conn, _init_sqlite, _upsert_sqlite
from app.services.scan_watcher import ScanWatcher

SESSION_ID = "watcher-w1-box7-13"
SOURCE_DIR = DATA_DIR / "uploads" / "watcher" / "w1" / "Box7-13"
FIRST_REPAIRED_SCAN = 175
KEEP_CARDS = 87


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    _init_sqlite()
    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT data FROM session_store WHERE id = ? AND user_id = ?", (SESSION_ID, "dev-user")
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise RuntimeError(f"Session {SESSION_ID} not found")
    original = json.loads(row["data"])
    scans = [SOURCE_DIR / f"img_{number:04d}.png" for number in range(FIRST_REPAIRED_SCAN, 449)]
    missing = [str(path) for path in scans if not path.is_file()]
    if missing:
        raise RuntimeError(f"Missing repair inputs: {missing[:5]}")
    if len(scans) % 2:
        raise RuntimeError("Repair scan range must contain complete front/back pairs")

    backup_dir = DATA_DIR / "session_backups"
    backup_dir.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    backup_path = backup_dir / f"{SESSION_ID}-{stamp}.json"
    backup_path.write_text(json.dumps(original, indent=2))

    temp_root = Path(tempfile.mkdtemp(prefix="box7-13-repair-"))
    repair_name = "Box7-13-repaired"
    input_dir = temp_root / repair_name
    input_dir.mkdir()
    for source in scans:
        target = input_dir / source.name
        try:
            os.link(source, target)
        except OSError:
            shutil.copy2(source, target)

    watcher = ScanWatcher.__new__(ScanWatcher)
    watcher._prefix = "repair"
    watcher._language = original.get("language", "en")
    watcher._game = "pokemon"
    watcher._mode = "front-back"
    watcher._move_processed = False
    watcher._shutting_down = threading.Event()
    watcher._unpaired_fronts = {}

    temp_session_id = f"watcher-repair-{repair_name.lower()}"
    watcher._process_batch_locked(repair_name, sorted(input_dir.iterdir()), skip_stability=True)

    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT data FROM session_store WHERE id = ? AND user_id = ?", (temp_session_id, "dev-user")
        ).fetchone()
        if row is None:
            raise RuntimeError("Temporary repair session was not created")
        repaired = json.loads(row["data"])["cards"]
        if len(repaired) != 137:
            raise RuntimeError(f"Expected 137 rebuilt cards, got {len(repaired)}")

        cards = original["cards"][:KEEP_CARDS] + repaired
        for position, card in enumerate(cards, start=1):
            card["sessionId"] = SESSION_ID
            card.setdefault("storage", {})["locationLabel"] = "Box7-13"
            card["storage"]["position"] = position
            for key in ("preview", "backPreview"):
                value = card.get(key)
                if value and position > KEEP_CARDS:
                    card[key] = f"/uploads/watcher/w1/Box7-13/{Path(value).name}"

        fixed = {
            **original,
            "cards": cards,
            "cardCount": len(cards),
            "identifiedCount": sum(1 for card in cards if card.get("status") == "identified"),
            "updatedAt": datetime.now(UTC).isoformat(),
        }
        conn.execute("BEGIN IMMEDIATE")
        _upsert_sqlite(conn, "dev-user", fixed, _build_summary(fixed))
        conn.execute("DELETE FROM session_store WHERE id = ? AND user_id = ?", (temp_session_id, "dev-user"))
        conn.commit()
    finally:
        conn.close()
        shutil.rmtree(temp_root, ignore_errors=True)
        shutil.rmtree(DATA_DIR / "uploads" / "watcher" / "repair" / repair_name, ignore_errors=True)
        shutil.rmtree(DATA_DIR / "raw_cache" / f"{repair_name.lower()}-raw", ignore_errors=True)
        watcher_conn = watcher_db._get_conn()
        try:
            watcher_conn.execute("DELETE FROM watcher_processed_files WHERE subfolder = ?", (repair_name,))
            watcher_conn.commit()
        finally:
            watcher_conn.close()

    print(f"Repaired {SESSION_ID}: 225 malformed records -> 224 paired cards")
    print(f"Backup: {backup_path}")


if __name__ == "__main__":
    main()
