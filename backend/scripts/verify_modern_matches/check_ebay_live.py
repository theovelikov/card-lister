#!/usr/bin/env python3
"""Read the LIVE eBay title/quantity for every listing referenced by the review.

Read-only (GetItem). Writes ``ebay_live_state.json`` = {item_id: {title, status,
quantity_available, error}} which build_review_html uses to hide listings the user
already fixed by hand (live title already reflects the correct set), instead of
requiring a byte-exact match to our generated title.

Must run with the persisted eBay mode loaded (production vs sandbox) — a standalone
import defaults to sandbox and every production listing returns "cannot be accessed".
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.config import load_persisted_settings, settings
from scripts.verify_modern_matches import common


def _item_ids() -> set[str]:
    ids: set[str] = set()
    for name in ("pending_ebay_pushes.jsonl", "pending_ebay_moves.jsonl"):
        p = common.OUT_DIR / name
        if not p.exists():
            continue
        for line in p.read_text().splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            for k in ("item_id", "source_item_id", "target_item_id"):
                if d.get(k):
                    ids.add(str(d[k]))
    return ids


async def main() -> None:
    load_persisted_settings()  # the step that switches to the real (production) account
    print(f"[ebay] use_sandbox={settings.ebay_use_sandbox}")
    from app.services.ebay_trading_read import get_items_batch

    ids = sorted(_item_ids())
    print(f"[ebay] reading {len(ids)} listing(s) live (GetItem, read-only)…")
    live = await get_items_batch(ids, concurrency=5)
    state = {
        it: {
            "title": r.get("title"),
            "status": r.get("status"),
            "error": r.get("error"),
            "listing_status": r.get("listing_status"),
            "quantity_available": r.get("quantity_available"),
        }
        for it, r in live.items()
    }
    common.ensure_out_dir()
    out = common.OUT_DIR / "ebay_live_state.json"
    out.write_text(json.dumps(state, indent=2))
    ok = sum(1 for v in state.values() if v.get("title"))
    print(f"[ebay] wrote {out} — {ok}/{len(ids)} returned a live title")


if __name__ == "__main__":
    asyncio.run(main())
