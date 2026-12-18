#!/usr/bin/env python3
"""One-shot script to process unprocessed tcg4-1 files."""

import json
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import watcher_db
from app.services.identification import CardIdentifier

SUBFOLDER = "tcg4-1"
SESSION_ID = "watcher-w0-tcg4-1"
PREFIX = "w0"
TCG_DIR = Path.home() / "Documents" / "Pokemon Card Lister" / "TCG" / "tcg4-1"
IMAGE_EXTENSIONS = {".bmp", ".jpeg", ".jpg", ".png", ".tif", ".tiff"}

# Find unprocessed files
raw_files = sorted(
    [f for f in TCG_DIR.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTENSIONS],
    key=lambda p: p.name,
)
unprocessed = []
for f in raw_files:
    if not watcher_db.is_file_processed(str(f)):
        unprocessed.append(f)

print(f"Found {len(unprocessed)} unprocessed files out of {len(raw_files)} total")
if not unprocessed:
    print("Nothing to do")
    sys.exit(0)

identifier = CardIdentifier.get_instance()
uploads_dir = Path(__file__).resolve().parent.parent / "data" / "uploads" / "watcher" / PREFIX / SUBFOLDER
uploads_dir.mkdir(parents=True, exist_ok=True)

# Load existing session
import contextlib

from app.db.session_store_db import _build_summary, _get_conn, _init_sqlite, _upsert_sqlite

_init_sqlite()
conn = _get_conn()
try:
    row = conn.execute(
        "SELECT data FROM session_store WHERE id = ? AND user_id = ?", (SESSION_ID, "dev-user")
    ).fetchone()
    if row:
        existing_data = json.loads(row["data"])
        existing_cards = existing_data.get("cards", [])
        existing_created_at = existing_data.get("createdAt", datetime.now(UTC).isoformat())
    else:
        existing_cards = []
        existing_created_at = datetime.now(UTC).isoformat()
finally:
    conn.close()

print(f"Existing session has {len(existing_cards)} cards")

position_offset = watcher_db.count_processed_in_subfolder(SUBFOLDER)
cards = []
errors = 0
processed = 0


def identify_one(i, front_path):
    global errors, processed
    card_id = f"watcher-{uuid4().hex[:8]}"
    position = position_offset + i + 1

    front_dest = uploads_dir / front_path.name
    if not front_dest.exists():
        shutil.copy2(front_path, front_dest)
    front_preview = f"/uploads/watcher/{PREFIX}/{SUBFOLDER}/{front_path.name}"

    try:
        image = Image.open(front_path).convert("RGB")
        result = identifier.identify(image, use_ocr_fallback=True, language="en", verify_set=True)
        card_dict = {
            "id": card_id,
            "preview": front_preview,
            "sessionId": SESSION_ID,
            "status": "identified",
            "result": result.model_dump(mode="json"),
            "storage": {"locationLabel": SUBFOLDER, "position": position},
        }
        # Record in watcher DB
        fhash = watcher_db.file_hash(front_path)
        watcher_db.record_processed_file(str(front_path), fhash, SESSION_ID, SUBFOLDER, status="success")
        # Move to _processed
        processed_dir = front_path.parent / "_processed"
        processed_dir.mkdir(exist_ok=True)
        dest = processed_dir / front_path.name
        with contextlib.suppress(OSError):
            shutil.move(str(front_path), str(dest))
        processed += 1
        return card_dict
    except Exception as e:
        print(f"  ERROR {front_path.name}: {e}")
        fhash = watcher_db.file_hash(front_path)
        watcher_db.record_processed_file(str(front_path), fhash, SESSION_ID, SUBFOLDER, status="error")
        errors += 1
        return {
            "id": card_id,
            "preview": front_preview,
            "sessionId": SESSION_ID,
            "status": "error",
            "storage": {"locationLabel": SUBFOLDER, "position": position},
        }


start = time.time()
with ThreadPoolExecutor(max_workers=4, thread_name_prefix="reprocess") as pool:
    futures = [pool.submit(identify_one, i, f) for i, f in enumerate(unprocessed)]
    for i, fut in enumerate(futures):
        card = fut.result()
        cards.append(card)
        if (i + 1) % 20 == 0:
            elapsed = time.time() - start
            rate = (i + 1) / elapsed
            remaining = (len(unprocessed) - i - 1) / rate
            print(f"  Progress: {i + 1}/{len(unprocessed)} ({processed} ok, {errors} err) - {remaining:.0f}s remaining")

elapsed = time.time() - start
print(f"\nDone in {elapsed:.1f}s: {processed} identified, {errors} errors")

# Merge into session
existing_previews = {c["preview"] for c in existing_cards if "preview" in c}
new_cards = [c for c in cards if c.get("preview") not in existing_previews]
all_cards = existing_cards + new_cards
total_identified = sum(1 for c in all_cards if c.get("status") == "identified")

now = datetime.now(UTC).isoformat()
session_data = {
    "id": SESSION_ID,
    "name": SUBFOLDER,
    "createdAt": existing_created_at,
    "updatedAt": now,
    "cardCount": len(all_cards),
    "identifiedCount": total_identified,
    "cards": all_cards,
    "sessions": [
        {
            "id": SESSION_ID,
            "name": SUBFOLDER,
            "createdAt": existing_created_at,
            "cardIds": [c["id"] for c in all_cards],
            "mode": "front-only",
        }
    ],
    "settings": {
        "shipping_type": "Flat",
        "shipping_service": "USPSFirstClass",
        "shipping_cost": 1.0,
        "returns_accepted": True,
    },
}

_upsert_sqlite(SESSION_ID, "dev-user", session_data, _build_summary(session_data))
print(f"Session updated: {len(all_cards)} total cards ({total_identified} identified)")
